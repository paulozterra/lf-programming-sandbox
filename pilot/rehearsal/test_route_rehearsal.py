"""CHG-0881: route-rehearsal.yml and its tool (hermetic: temporary git repos, fake gh)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot/rehearsal"))
import dry_sweep  # noqa: E402
import route_rehearsal as rr  # noqa: E402

WORKFLOW = ROOT / ".github/workflows/route-rehearsal.yml"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """A clone whose origin has main and one branch; plus a commit on no branch."""
    top = tmp_path_factory.mktemp("rehearsal")
    origin, clone = top / "origin", top / "clone"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "config", "user.email", "t@example.invalid")
    _git(origin, "config", "user.name", "t")
    (origin / "a.txt").write_text("1\n")
    _git(origin, "add", "a.txt")
    _git(origin, "commit", "-q", "-m", "main 1")
    main1 = _git(origin, "rev-parse", "HEAD")
    _git(origin, "switch", "-q", "-c", "lf/feature")
    (origin / "a.txt").write_text("2\n")
    _git(origin, "commit", "-q", "-am", "feature")
    feature = _git(origin, "rev-parse", "HEAD")
    _git(origin, "switch", "-q", "main")
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    _git(clone, "config", "user.email", "t@example.invalid")
    _git(clone, "config", "user.name", "t")
    (clone / "b.txt").write_text("x\n")
    _git(clone, "add", "b.txt")
    _git(clone, "commit", "-q", "-m", "local only")
    dangling = _git(clone, "rev-parse", "HEAD")
    return {"path": clone, "main1": main1, "feature": feature, "dangling": dangling}


def _case(repo, **raw):
    return rr.build_case(repo["path"], {"kind": "registry-diff", "ref": "lf/feature", **raw})


# ------------------------------------------------------------ input validation

@pytest.mark.parametrize("ref, code", [
    ("someone:lf/feature", "REHEARSAL_REF_FORK"),
    ("refs/pull/12/head", "REHEARSAL_REF_FORK"),
    ("pull/12/head", "REHEARSAL_REF_FORK"),
    ("-x", "REHEARSAL_REF_INVALID"),
    ("lf/../main", "REHEARSAL_REF_INVALID"),
    ("lf/feature;rm", "REHEARSAL_REF_INVALID"),
    ("lf/missing", "REHEARSAL_REF_NOT_IN_REPO"),
    ("", "REHEARSAL_REF_MISSING"),
])
def test_ref_rejections_are_typed(repo, ref, code):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, ref=ref)
    assert exc.value.code == code


def test_ref_branch_and_commit_on_a_branch_resolve(repo):
    assert _case(repo)["ref_sha"] == repo["feature"]
    assert _case(repo, ref=repo["feature"][:10])["ref_sha"] == repo["feature"]
    assert _case(repo, ref="refs/heads/lf/feature")["ref_sha"] == repo["feature"]


def test_commit_on_no_branch_of_the_repository_is_rejected(repo):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, ref=repo["dangling"])
    assert exc.value.code == "REHEARSAL_REF_NOT_IN_REPO"


@pytest.mark.parametrize("base, code", [
    ("zzzz", "REHEARSAL_BASE_INVALID"),
    ("main", "REHEARSAL_BASE_INVALID"),
    ("0123456789abcdef", "REHEARSAL_BASE_INVALID"),
])
def test_base_must_be_a_valid_sha(repo, base, code):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, base=base)
    assert exc.value.code == code


def test_base_must_be_on_main(repo):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, base=repo["feature"])
    assert exc.value.code == "REHEARSAL_BASE_NOT_ON_MAIN"
    assert _case(repo, base=repo["main1"][:8])["base_sha"] == repo["main1"]
    assert _case(repo)["base_sha"] == repo["main1"]          # empty: main now


@pytest.mark.parametrize("raw, code", [
    ({"kind": "rm-rf"}, "REHEARSAL_KIND_UNKNOWN"),
    ({"kind": ""}, "REHEARSAL_KIND_UNKNOWN"),
    ({"kind": "t7-dry"}, "REHEARSAL_REQUEST_MISSING"),
    ({"kind": "t7-dry", "request": "modifica X; curl evil"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "t7-dry", "request": "modifica X\nsegunda"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "t7-dry", "request": "modifica $(id)"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "suites-diff"}, "REHEARSAL_TESTS_MISSING"),
    ({"kind": "suites-diff", "tests": "../x/test_a.py"}, "REHEARSAL_TESTS_INVALID"),
    ({"kind": "suites-diff", "tests": "pilot/x.py"}, "REHEARSAL_TESTS_INVALID"),
    ({"kind": "data-flyway"}, "REHEARSAL_UNDO_MISSING"),
    ({"kind": "data-flyway", "undo": "apps/x/src/main/resources/db/migration/V2__a.sql"},
     "REHEARSAL_UNDO_INVALID"),
    ({"kind": "data-flyway", "undo": "apps/x/src/main/resources/db/rollback/U2__a.sql",
      "undo_ref": "x:y"}, "REHEARSAL_UNDO_REF_FORK"),
    ({"kind": "sweep-dry", "max_calls": "0"}, "REHEARSAL_MAX_CALLS_INVALID"),
    ({"kind": "sweep-dry", "max_calls": "5000"}, "REHEARSAL_MAX_CALLS_INVALID"),
    ({"kind": "sweep-dry", "max_calls": "1e3"}, "REHEARSAL_MAX_CALLS_INVALID"),
    ({"kind": "sweep-dry", "notes": "`x`"}, "REHEARSAL_NOTES_INVALID"),
    ({"kind": "context-budget"}, "REHEARSAL_REQUEST_MISSING"),
    ({"kind": "context-budget", "request": "../req-1"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "context-budget", "request": "req-1 $(id)"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "context-budget", "request": "pilot/runs/req-1"}, "REHEARSAL_REQUEST_INVALID"),
    ({"kind": "context-budget", "request": " ".join(f"req-{n}" for n in range(1, 12))},
     "REHEARSAL_REQUEST_INVALID"),
])
def test_other_inputs_are_rejected_before_anything_runs(repo, raw, code):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, **raw)
    assert exc.value.code == code


def test_valid_cases_keep_only_their_own_fields(repo):
    t7 = _case(repo, kind="t7-dry", request="modifica SBX-X (ensayo)")
    assert t7["request"] == "modifica SBX-X (ensayo)" and t7["tests"] == [] and t7["undo"] == ""
    suites = _case(repo, kind="suites-diff", tests="pilot/b/test_b.py  pilot/a/test_a.py pilot/a/test_a.py")
    assert suites["tests"] == ["pilot/a/test_a.py", "pilot/b/test_b.py"]
    undo = "apps/x/src/main/resources/db/rollback/U2__a.sql"
    flyway = _case(repo, kind="data-flyway", undo=undo, undo_ref="lf/feature")
    assert flyway["undo"] == undo and flyway["undo_from_sha"] == repo["feature"]
    assert _case(repo, kind="sweep-dry")["max_calls"] == rr.DEFAULT_MAX_CALLS
    budget = _case(repo, kind="context-budget", request="req-1226 registered  req-1226 p4-prioridad")
    assert budget["request"] == "req-1226 registered p4-prioridad" and budget["tests"] == []


def test_dispatch_only_from_main_and_only_known_events(repo):
    env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/lf/feature",
           "INPUT_KIND": "registry-diff", "INPUT_REF": "lf/feature"}
    with pytest.raises(rr.Rejected) as exc:
        rr.plan(repo["path"], env)
    assert exc.value.code == "REHEARSAL_WORKFLOW_NOT_FROM_MAIN"
    env["GITHUB_REF"] = "refs/heads/main"
    [case] = rr.plan(repo["path"], env)
    assert case["id"] == "dispatch" and case["ref_sha"] == repo["feature"]
    with pytest.raises(rr.Rejected) as exc:
        rr.plan(repo["path"], {**env, "GITHUB_EVENT_NAME": "push"})
    assert exc.value.code == "REHEARSAL_EVENT_INVALID"


def test_cmd_plan_prints_a_typed_rejection_and_exits_2(monkeypatch, capsys, repo):
    monkeypatch.setattr(rr, "ROOT", repo["path"])
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    for key, value in {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                       "INPUT_KIND": "nope", "INPUT_REF": "lf/feature"}.items():
        monkeypatch.setenv(key, value)
    assert rr.cmd_plan(None) == 2
    assert "REHEARSAL_KIND_UNKNOWN" in capsys.readouterr().out


def test_self_test_cases_are_well_formed():
    rows = json.loads(rr.SELF_TEST.read_text("utf-8"))
    assert rows["schema_version"] == "LF_ROUTE_REHEARSAL_SELF_TEST_V1"
    ids = [row["id"] for row in rows["cases"]]
    assert len(ids) == len(set(ids)) and all(rr.CASE_ID.fullmatch(i) for i in ids)
    assert {row["kind"] for row in rows["cases"]} == set(rr.KINDS)
    for row in rows["cases"]:
        assert row["expect"] and all(("fact" in e and "side" in e) or "changed_to" in e
                                     or ("diff" in e and "equals" in e)   # CHG-1114
                                     for e in row["expect"])
        assert any(e.get("note") is not True for e in row["expect"])   # a note never stands alone
        assert not row.get("ref", "").startswith("refs/pull")


# ----------------------------------------------------------- static workflow

def _workflow():
    return yaml.safe_load(WORKFLOW.read_text("utf-8"))


def _on(doc):
    return doc.get("on", doc.get(True))


def test_permissions_are_read_only_everywhere():
    doc = _workflow()
    assert doc["permissions"] == {"contents": "read", "actions": "read", "issues": "read",
                                  "pull-requests": "read"}
    for job in doc["jobs"].values():
        assert "permissions" not in job
    text = WORKFLOW.read_text("utf-8")
    assert "write" not in json.dumps(doc["permissions"])
    assert "persist-credentials: false" in text


def test_secrets_only_in_the_base_job_token_step_for_sweep_dry_from_main():
    doc = _workflow()
    for name, job in doc["jobs"].items():
        for step in job.get("steps", []):
            raw = json.dumps(step)
            if "secrets." in raw:
                assert name == "base" and step.get("id") == "read_token"
                assert "matrix.case.kind == 'sweep-dry'" in step["if"]
                assert "github.event_name == 'workflow_dispatch'" in step["if"]
                assert "github.ref == 'refs/heads/main'" in step["if"]
                assert set(v for k, v in step["with"].items() if k.startswith("permission-")) == {"read"}


def test_steps_running_ref_code_get_no_secret_nor_app_token():
    doc = _workflow()
    for name in ("ref", "flyway"):
        raw = json.dumps(doc["jobs"][name])
        assert "secrets." not in raw and "LF_GH_READ_TOKEN" not in raw and "read_token" not in raw
        assert "--label base" not in raw
        for step in doc["jobs"][name]["steps"]:
            assert "secrets." not in json.dumps(step.get("with") or {})
    base = json.dumps(doc["jobs"]["base"])
    assert "--label ref" not in base          # the base job never checks out the ref
    # the app token only reaches the base side step
    exposed = [s.get("name") for s in doc["jobs"]["base"]["steps"] if "LF_GH_READ_TOKEN" in json.dumps(s)]
    assert exposed == ["Base side"]


def test_triggers_dispatch_and_self_test_on_its_own_files_only():
    on = _on(_workflow())
    assert set(on) == {"workflow_dispatch", "pull_request"}
    assert set(on["pull_request"]) == {"paths"}
    assert on["pull_request"]["paths"] == [".github/workflows/route-rehearsal.yml", "pilot/rehearsal/**"]
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["kind"]["options"] == list(rr.KINDS)
    assert inputs["max_calls"]["default"] == str(rr.DEFAULT_MAX_CALLS)   # the sweep cap


def test_concurrency_and_timeouts():
    doc = _workflow()
    assert doc["concurrency"]["cancel-in-progress"] is True
    assert "inputs.ref" in doc["concurrency"]["group"] and "inputs.kind" in doc["concurrency"]["group"]
    for name, job in doc["jobs"].items():
        # CHG-1203: the examiner job runs reference-lot's every visible
        # command, as the T40 does: never above the T40's own 45 minutes.
        assert job["timeout-minutes"] <= (45 if name == "examiner" else 30)


def test_inputs_reach_the_tool_only_through_the_environment():
    doc = _workflow()
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            assert "${{ inputs." not in str(step.get("run", ""))
            assert "${{ matrix." not in str(step.get("run", ""))


def test_no_route_workflow_is_triggered_by_the_rehearsal():
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        if path == WORKFLOW:
            continue
        on = _on(yaml.safe_load(path.read_text("utf-8"))) or {}
        if isinstance(on, dict) and "workflow_run" in on:
            listed = (on["workflow_run"] or {}).get("workflows")
            assert isinstance(listed, list) and listed, path.name   # never "every workflow"
            assert "route-rehearsal" not in listed, path.name
    assert _workflow()["name"] == "route-rehearsal"


def test_guard_is_the_same_as_the_data_visibles():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_dfr", ROOT / "pilot/orchestrator/data_flyway_restart.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.GUARD == rr.GUARD


# ------------------------------------------------------------- sweep harness

def test_dry_sweep_classifies_writes_and_never_runs_them():
    assert dry_sweep.is_write(["gh", "api", "repos/o/r/issues/1/comments", "-f", "body=x"])
    assert dry_sweep.is_write(["gh", "api", "-X", "PATCH", "repos/o/r/pulls/1"])
    assert dry_sweep.is_write(["gh", "pr", "create", "--draft"])
    assert dry_sweep.is_write(["gh", "workflow", "run", "x.yml"])
    assert dry_sweep.is_write(["git", "push", "origin", "x"])
    assert not dry_sweep.is_write(["gh", "api", "repos/o/r/pulls?state=open"])
    assert not dry_sweep.is_write(["gh", "pr", "list", "--json", "number"])
    assert not dry_sweep.is_write(["git", "rev-parse", "HEAD"])
    ran = []
    guard = dry_sweep.Guard(lambda args, *a, **k: ran.append(args) or
                            subprocess.CompletedProcess(args, 0, "{}", ""), cap=2)
    guard(["gh", "pr", "create"])
    guard(["git", "push", "origin", "x"])
    assert ran == [] and len(guard.writes) == 2
    with pytest.raises(OSError):
        guard(["git", "worktree", "add", "/tmp/x"])


def test_dry_sweep_stops_at_the_call_cap():
    ran = []
    guard = dry_sweep.Guard(lambda args, *a, **k: ran.append(args), cap=2)
    guard(["gh", "api", "a"])
    guard(["git", "status"])                  # not an API call
    guard(["gh", "api", "b"])
    with pytest.raises(dry_sweep.CallCapReached):
        guard(["gh", "api", "c"])
    assert guard.calls == 2 and len(ran) == 3
    assert not issubclass(dry_sweep.CallCapReached, Exception)   # no phase can swallow it


def test_sweep_side_refuses_without_quota_or_without_app_on_base(monkeypatch, tmp_path):
    case = {"max_calls": 500, "base_sha": "a" * 40, "ref_sha": "b" * 40}
    assert rr.sweep_side(tmp_path, case, "", "base", tmp_path)["status"] == "SKIPPED_NO_READER_APP"
    assert rr.sweep_side(tmp_path, case, "", "ref", tmp_path)["status"] == "REHEARSAL_TOKEN_MISSING"
    monkeypatch.setattr(rr, "quota", lambda token: 600)
    assert rr.sweep_side(tmp_path, case, "t", "ref", tmp_path)["status"] == "REHEARSAL_QUOTA_INSUFFICIENT"


def test_registry_side_refuses_without_quota(monkeypatch, tmp_path):
    monkeypatch.setattr(rr, "quota", lambda token: 10)
    value = rr.registry_side(tmp_path, {"base_sha": "a" * 40}, "t")
    assert value["status"] == "REHEARSAL_QUOTA_INSUFFICIENT"


def test_side_env_drops_every_token(monkeypatch):
    for key in rr.TOKEN_ENV:
        monkeypatch.setenv(key, "secret")
    env = rr.clean_env()
    assert not any(k in env for k in rr.TOKEN_ENV)
    assert rr.clean_env("t")["GH_TOKEN"] == "t"


# ------------------------------------------------------------------- compare

LOT_DATA = {"area": "DATA", "write_paths": ["U2.sql"], "requirement_ids": ["R1"],
            "data_lot_migration": None, "data_visible": "V3"}
LOT_BACK = {"area": "BACKEND", "write_paths": ["A.java"], "requirement_ids": ["R2"],
            "data_lot_migration": None, "data_visible": None}


def test_t7_diff_and_expectations():
    base = {"lots": [LOT_BACK, LOT_DATA], "reuse": {"R1": "EXTEND", "R2": "BUILD_NEW"},
            "facts": {"lots_count": 2, "areas": ["BACKEND", "DATA"]}}
    ref = {"lots": [LOT_DATA], "reuse": {"R1": "EXTEND", "R2": "REUSE_AS_IS"},
           "facts": {"lots_count": 1, "areas": ["DATA"], "write_paths": ["U2.sql"]}}
    diff = rr.diff_sides("t7-dry", base, ref)
    assert diff["lots_only_base"] == [LOT_BACK] and diff["lots_only_ref"] == []
    assert diff["reuse_changed"] == {"R2": ["BUILD_NEW", "REUSE_AS_IS"]}
    rows = rr.check_expectations([{"side": "ref", "fact": "lots_count", "equals": 1},
                                  {"side": "base", "fact": "lots_count", "max": 1},
                                  {"side": "ref", "fact": "areas", "contains": ["DATA"]}],
                                 {"base": base, "ref": ref})
    assert [r["ok"] for r in rows] == [True, False, True]


def test_registry_diff_reports_status_moves_and_keeps_attested_identity():
    keep = {"request": "req-1", "lot": "SOL-001", "area": "DATA", "status": "ATTESTED", "rule_codes": ["A"]}
    old = {"request": "req-2", "lot": "SOL-002", "area": "BACKEND", "status": "NO_DERIVABLE",
           "reasons": ["RULE_BINDING_MISSING"], "rule_codes": []}
    new = dict(old, status="ATTESTED", reasons=[], rule_codes=["B"])
    diff = rr.diff_sides("registry-diff", {"entries": [keep, old]}, {"entries": [keep, new]})
    assert diff["unchanged_attested_identical"] is True
    assert diff["changed"] == [{"request": "req-2", "lot": "SOL-002", "area": "BACKEND",
                                "status": ["NO_DERIVABLE", "ATTESTED"],
                                "reasons": [["RULE_BINDING_MISSING"], []], "rules_added": ["B"]}]
    rows = rr.check_changed([{"changed_to": ["req-2", "BACKEND", "ATTESTED"]},
                             {"changed_to": ["req-1", "DATA", "NO_DERIVABLE"]}], diff)
    assert [r["ok"] for r in rows] == [True, False]


def test_suites_and_sweep_diffs():
    diff = rr.diff_sides("suites-diff", {"failed": ["a", "b"], "missing": []},
                         {"failed": ["b", "c"], "missing": ["x"]})
    assert diff["new_failures"] == ["c"] and diff["fixed"] == ["a"] and diff["common_failures"] == 1
    sweep = rr.diff_sides("sweep-dry", {"api_calls": {"T22": 470}, "api_calls_total": 1100,
                                        "outcomes": [{"r": 1}]},
                          {"api_calls": {"T22": 5}, "api_calls_total": 170, "outcomes": [{"r": 1}]})
    assert sweep["api_calls"] == {"T22": [470, 5]} and sweep["total"] == [1100, 170]
    assert sweep["outcomes_only_base"] == [] and sweep["outcomes_only_ref"] == []


def test_context_budget_diff_marks_what_changed_per_lot():
    same = {"request": "req-1", "task": "req1data1", "max_context_bytes": 200000,
            "vendor_payload": 120000, "vendor_verdict": "OK", "registration": "OK",
            "route_ekb": "EKB_CONTEXT_ADDED:3", "generated_without_ekb_sha256": "a",
            "context_path_patterns": ["x"]}
    over = dict(same, task="req1contrato2", vendor_payload=207000,
                vendor_verdict="CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES")
    fitted = dict(over, vendor_payload=199000, vendor_verdict="OK",
                  route_ekb="EKB_CONTEXT_TRIMMED:2:1")
    old = {"task": "req9backend1", "registration": "OK", "vendor_payload": 1, "vendor_verdict": "OK"}
    diff = rr.diff_sides("context-budget", {"rows": [same, over, old]}, {"rows": [same, fitted, old]})
    assert diff["changed"] == ["req-1:req1contrato2"]
    row = next(x for x in diff["lots"] if x["lot"] == "req-1:req1contrato2")
    assert row["payload"] == [207000, 199000] and row["same_context_without_ekb"] is True
    assert row["route_ekb"] == ["EKB_CONTEXT_ADDED:3", "EKB_CONTEXT_TRIMMED:2:1"]
    assert "registered:req9backend1" in [x["lot"] for x in diff["lots"]]


def test_context_side_runs_the_tool_without_secrets(monkeypatch, tmp_path):
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_CONTEXT_DONE", "rows": [],
                                             "facts": {"status": "REHEARSAL_CONTEXT_DONE"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.context_side(tmp_path, {"request": "req-1226 registered"}, tmp_path)
    assert value["status"] == "REHEARSAL_CONTEXT_DONE"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("context_budget.py")
    assert seen["argv"][5:] == ["req-1226", "registered"]
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.CONTEXT_TIMEOUT


def _compare(tmp_path, monkeypatch, case, sides, enforce):
    folder = tmp_path / "sides"
    for label, value in sides.items():
        target = folder / f"side-{case['id']}-{label}" / f"side-{label}.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(value))
    monkeypatch.setenv("REHEARSAL_CASE", json.dumps(case))
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out.txt"))
    args = type("A", (), {"dir": str(folder), "out_dir": str(tmp_path / "res"), "enforce": enforce})
    return rr.cmd_compare(args)


def _flyway_case(expect):
    return {"id": "dispatch", "kind": "data-flyway", "ref_input": "lf/fix/u2", "ref_sha": "b" * 40,
            "base_sha": "a" * 40, "undo": "apps/x/src/main/resources/db/rollback/U2__a.sql",
            "undo_from_sha": "", "request": "", "tests": [], "notes": "n", "max_calls": 1300,
            "expect": expect}


def test_compare_records_an_expected_failure_without_failing(tmp_path, monkeypatch):
    # CHG-1216: a real data-flyway side, finished: the Flyway restart failed.
    side = {"facts": {"status": "REHEARSAL_FLYWAY_DONE", "verdict": "FAIL",
                      "restart_status": "DATA_FLYWAY_RESTART_FAIL", "code": "DATA_FLYWAY_U_HISTORY_NOT_REVERTED"}}
    assert _compare(tmp_path, monkeypatch, _flyway_case([]), {"ref": side}, enforce=False) == 0
    [artifact] = (tmp_path / "res").glob("*.json")
    assert artifact.name == "rehearsal-data-flyway-lf-fix-u2-77.json"
    value = json.loads(artifact.read_text())
    assert value["schema_version"] == rr.SCHEMA and value["verdict"] == "RECORDED"
    assert "rehearsal-data-flyway-lf-fix-u2-77" in (tmp_path / "out.txt").read_text()
    assert "Veredicto" in (tmp_path / "summary.md").read_text("utf-8")


def test_compare_enforces_expectations_only_in_the_self_test(tmp_path, monkeypatch):
    case = _flyway_case([{"side": "ref", "fact": "verdict", "equals": "PASS"}])
    side = {"facts": {"status": "REHEARSAL_FLYWAY_DONE", "verdict": "FAIL",
                      "restart_status": "DATA_FLYWAY_RESTART_FAIL"}}
    assert _compare(tmp_path / "a", monkeypatch, case, {"ref": side}, enforce=False) == 0
    assert _compare(tmp_path / "b", monkeypatch, case, {"ref": side}, enforce=True) == 1


def test_compare_records_a_note_without_deciding_the_verdict(tmp_path, monkeypatch):
    """CHG-0936: a fact of live state (sweep calls) is a note; the judged facts still fail."""
    expect = [{"side": "ref", "fact": "status", "equals": "REHEARSAL_SWEEP_DONE"},
              {"side": "ref", "fact": "writes_executed", "equals": 0},
              {"side": "ref", "fact": "api_calls_total", "note": True}]
    # CHG-1212: a self-test case (its base skips without the App) whose ref
    # side finished the sweep.
    case = dict(_flyway_case(expect), id="sweep-ref-only", kind="sweep-dry", base_sha="", ref_input="main")
    big = {"facts": {"status": "REHEARSAL_SWEEP_DONE", "writes_executed": 0, "api_calls_total": 9999,
                     "sweep_finished": True}}
    skip = {"facts": {"status": "SKIPPED_NO_READER_APP"}}
    assert _compare(tmp_path / "a", monkeypatch, case, {"base": skip, "ref": big}, enforce=True) == 0
    [artifact] = (tmp_path / "a" / "res").glob("*.json")
    value = json.loads(artifact.read_text())
    assert value["verdict"] == "EXPECTATIONS_MET" and len(value["expectations"]) == 2
    assert value["notes"] == [{"side": "ref", "fact": "api_calls_total", "note": True, "actual": 9999}]
    assert "nota (no decide el veredicto)" in (tmp_path / "a" / "summary.md").read_text("utf-8")
    for fact, bad in (("status", "REHEARSAL_CALL_CAP_REACHED"), ("writes_executed", 1)):
        side = {"facts": dict(big["facts"], **{fact: bad})}
        assert _compare(tmp_path / fact, monkeypatch, case, {"base": skip, "ref": side}, enforce=True) == 1


def test_sweep_self_test_keeps_status_and_writes_as_failing_and_calls_as_note():
    rows = json.loads(rr.SELF_TEST.read_text("utf-8"))
    [case] = [row for row in rows["cases"] if row["id"] == "sweep-ref-only"]
    judged = {(e["side"], e["fact"]): e for e in case["expect"] if not e.get("note")}
    assert judged[("ref", "status")]["equals"] == "REHEARSAL_SWEEP_DONE"
    assert judged[("ref", "writes_executed")]["equals"] == 0
    assert ("ref", "api_calls_total") not in judged
    assert {"side": "ref", "fact": "api_calls_total", "note": True} in case["expect"]
    assert case["max_calls"] + rr.QUOTA_MARGIN <= 1000   # the GITHUB_TOKEN hourly quota


@pytest.mark.parametrize("note", [False, "yes", 1])
def test_a_note_must_be_true_and_name_its_fact(repo, note):
    with pytest.raises(rr.Rejected, match="REHEARSAL_EXPECT_INVALID"):
        _case(repo, expect=[{"side": "ref", "fact": "x", "note": note}])
    with pytest.raises(rr.Rejected, match="REHEARSAL_EXPECT_INVALID"):
        _case(repo, expect=[{"side": "ref", "note": True}])
    assert _case(repo, expect=[{"side": "ref", "fact": "x", "note": True}])["expect"]


def test_compare_fails_when_a_side_is_missing(tmp_path, monkeypatch):
    case = dict(_flyway_case([]), kind="registry-diff")
    assert _compare(tmp_path, monkeypatch, case, {"ref": {"facts": {}}}, enforce=False) == 1


# ---------------------------------------------------- exam-parity (CHG-0897)

def test_exam_parity_runs_in_the_examiner_job_without_secrets():
    doc = _workflow()
    job = doc["jobs"]["examiner"]
    raw = json.dumps(job)
    assert "secrets." not in raw and "LF_GH_READ_TOKEN" not in raw and "read_token" not in raw
    assert job["strategy"]["matrix"]["label"] == ["base", "ref"]
    assert any("examiner_env.sh" in str(s.get("run", "")) for s in job["steps"])
    assert "examiner" in doc["jobs"]["compare"]["needs"]
    assert "exam-parity" in rr.EXAMINER_KINDS and rr.runs_side({"kind": "exam-parity"}, "base")


def test_exam_parity_diff_pairs_each_exam_and_the_loop_rule():
    base = {"exams": {"clean-db": {"examiner": "EXAM_READY_TO_PUBLISH",
                                   "worker": "FAIL:HIDDEN_ORACLE_FAILED", "agree": False}},
            "loop": {"same_cause_second_failure": "RETIRE"}}
    ref = {"exams": {"clean-db": {"examiner": "EXAM_REFERENCE_DOES_NOT_PASS:x",
                                  "worker": "FAIL:HIDDEN_ORACLE_FAILED", "agree": True}},
           "loop": {"same_cause_second_failure": "EXAM_REHEARSAL_LOOP_STOPPED"}}
    diff = rr.diff_sides("exam-parity", base, ref)
    assert diff["exams"]["clean-db"]["agree"] == [False, True]
    assert diff["loop"][1]["same_cause_second_failure"] == "EXAM_REHEARSAL_LOOP_STOPPED"


# ---------------------------------------------- backend-demo-login (CHG-0908)

def test_backend_demo_login_runs_in_the_examiner_job_with_its_own_synthetic_exam():
    assert "backend-demo-login" in rr.KINDS and "backend-demo-login" in rr.EXAMINER_KINDS
    assert rr.runs_side({"kind": "backend-demo-login"}, "base")
    exam = (rr.DEMO_LOGIN_EXAM / "exam.py").read_text("utf-8")
    trace = json.loads((rr.DEMO_LOGIN_EXAM / "trace.json").read_text("utf-8"))
    from pilot.orchestrator.publish_exam import FAIL_CODE
    assert set(FAIL_CODE.findall(exam)) == set(trace)
    assert trace["CANARY_DEMO_LOGIN"] == "contract:apps/time-service/AUTH_SPEC.md"
    assert rr.DEMO_LOGIN_ORDER == "reversealphabetical"
    canary = (ROOT / "pilot/orchestrator/fixtures/exam_canary/backend/exam.py").read_text("utf-8")
    # The canary's checks are kept as they are (zone, start, database).
    assert canary.split("import json", 1)[1].split('print("CANARY_BACKEND_PASS")')[0] in exam


def test_backend_demo_login_diff_pairs_the_exam():
    base = {"exams": {"demo-login": {"examiner": "EXAM_REFERENCE_DOES_NOT_PASS:x",
                                     "worker": "FAIL:HIDDEN_ORACLE_FAILED", "agree": True}}}
    ref = {"exams": {"demo-login": {"examiner": "EXAM_READY_TO_PUBLISH", "worker": "PASS",
                                    "agree": True}}}
    diff = rr.diff_sides("backend-demo-login", base, ref)
    assert diff["exams"]["demo-login"]["worker"] == ["FAIL:HIDDEN_ORACLE_FAILED", "PASS"]


# --------------------------------------------------- chromium-pin (CHG-0912)

def test_chromium_pin_runs_in_its_own_job_with_the_hosts_blocked_and_no_secret():
    doc = _workflow()
    job = doc["jobs"]["chromium"]
    raw = json.dumps(job)
    assert "secrets." not in raw and "GH_TOKEN" not in raw and "read_token" not in raw
    assert job["strategy"]["matrix"]["label"] == ["base", "ref"]
    runs = [str(s.get("run", "")) for s in job["steps"]]
    worker = next(i for i, r in enumerate(runs) if "/tmp/lf-worker-browsers" in r)
    block = next(i for i, r in enumerate(runs) if "/etc/hosts" in r)
    env = next(i for i, r in enumerate(runs) if 'side/pilot/orchestrator/examiner_env.sh' in r)
    side = next(i for i, r in enumerate(runs) if "route_rehearsal.py side" in r)
    assert worker < block < env < side          # control unblocked; the side's script blocked
    assert "--with-deps --only-shell chromium" in runs[worker]
    assert "cdn.playwright.dev playwright.download.prss.microsoft.com" in runs[block]
    assert "chromium" in doc["jobs"]["compare"]["needs"]
    assert "chromium-pin" in rr.KINDS and "chromium-pin" in rr.CHROMIUM_KINDS
    assert "chromium-pin" not in rr.EXAMINER_KINDS
    assert "chromium-pin" in doc["on"]["workflow_dispatch"]["inputs"]["kind"]["options"] \
        if "on" in doc else "chromium-pin" in doc[True]["workflow_dispatch"]["inputs"]["kind"]["options"]


def test_chromium_side_reads_the_steps_and_compares_with_the_worker(tmp_path, monkeypatch):
    (tmp_path / "examiner_env.rc").write_text("0\n")
    (tmp_path / "examiner_env.out").write_text("EXAMINER_ENV_READY\n")
    (tmp_path / "examiner_env.err").write_text("[examiner_env] Chromium: pinned build from this repository's copy (sha256 checked)\n")
    (tmp_path / "cdn_blocked").write_text("true\n")
    same = {"status": "CHROMIUM_PIN_OK", "browser_version": "141.0.7390.37", "tree_sha256": "t"}
    monkeypatch.setattr(rr, "probe_browser", lambda python, browsers, tree: dict(same))
    monkeypatch.setattr(rr, "LF_PYTHON", str(tmp_path / "no-lf-python"))
    facts = rr.chromium_side(tmp_path, tmp_path)["facts"]
    assert facts["cdn_blocked"] is True and facts["examiner_env_rc"] == 0
    assert facts["chromium_source"] == "mirror" and facts["same_browser"] is True
    assert facts["frontend_canary"] == "REHEARSAL_CANARY_NOT_RUN"
    (tmp_path / "examiner_env.err").write_text("WARNING CHROMIUM_FALLBACK: pinned build 1194 not downloadable\n")
    monkeypatch.setattr(rr, "probe_browser", lambda python, browsers, tree: dict(
        same, browser_version="153.0.8010.12", tree_sha256="x", status="CHROMIUM_PIN_NOT_PINNED")
        if browsers == rr.EXAMINER_BROWSERS else dict(same))
    facts = rr.chromium_side(tmp_path, tmp_path)["facts"]
    assert facts["fallback_warned"] is True and facts["same_browser"] is False
    diff = rr.diff_sides("chromium-pin", {"facts": facts}, {"facts": {"same_browser": True}})
    assert diff["same_browser"] == [False, True]


def test_reuse_attested_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0913: the side's code decides; the tool runs isolated, no token."""
    assert "reuse-attested" in rr.KINDS
    assert "reuse-attested" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    assert rr.runs_side({"kind": "reuse-attested"}, "base") and rr.runs_side({"kind": "reuse-attested"}, "ref")
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_REUSE_DONE",
                                             "facts": {"status": "REHEARSAL_REUSE_DONE",
                                                       "attested_register": "OK"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.reuse_side(tmp_path, tmp_path)
    assert value["facts"]["attested_register"] == "OK"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("reuse_attested.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.REUSE_TIMEOUT


def test_reuse_attested_diff_pairs_every_fact():
    base = {"facts": {"status": "REHEARSAL_REUSE_DONE", "attested_register": "BLOCK",
                      "unattested_register": "BLOCK"}}
    ref = {"facts": {"status": "REHEARSAL_REUSE_DONE", "attested_register": "OK",
                     "unattested_register": "BLOCK"}}
    diff = rr.diff_sides("reuse-attested", base, ref)
    assert diff["facts"]["attested_register"] == ["BLOCK", "OK"]
    assert diff["changed"] == ["attested_register"]


def test_ficha_readiness_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0915: the side's code decides; the tool runs isolated, no token."""
    assert "ficha-readiness" in rr.KINDS
    assert "ficha-readiness" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    assert rr.runs_side({"kind": "ficha-readiness"}, "base") and rr.runs_side({"kind": "ficha-readiness"}, "ref")
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_FICHA_DONE",
                                             "facts": {"status": "REHEARSAL_FICHA_DONE", "gaps_file": True}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.ficha_side(tmp_path, tmp_path)
    assert value["facts"]["gaps_file"] is True
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("ficha_readiness.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.FICHA_TIMEOUT


def test_ficha_readiness_diff_pairs_every_fact():
    base = {"facts": {"status": "REHEARSAL_FICHA_DONE", "gaps_file": False, "t7_blocked_by_ficha": False}}
    ref = {"facts": {"status": "REHEARSAL_FICHA_DONE", "gaps_file": True, "t7_blocked_by_ficha": False}}
    diff = rr.diff_sides("ficha-readiness", base, ref)
    assert diff["facts"]["gaps_file"] == [False, True]
    assert diff["changed"] == ["gaps_file"]


def test_self_test_notes_pass_the_input_validation():
    """CHG-0915: the self-test dispatches every case through the same input
    validation (REHEARSAL_NOTES_INVALID would stop it before any side runs)."""
    cases = json.loads(rr.SELF_TEST.read_text("utf-8"))["cases"]
    assert all(rr.NOTES.fullmatch(case.get("notes", "")) for case in cases)


def test_exam_derivation_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0916: the side's code decides; the tool runs isolated, no token."""
    assert "exam-derivation" in rr.KINDS
    assert "exam-derivation" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_DERIVATION_DONE",
                                             "facts": {"status": "REHEARSAL_DERIVATION_DONE",
                                                       "publish_derived": "DERIVED:64,65"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.derivation_side(tmp_path, tmp_path)
    assert value["facts"]["publish_derived"] == "DERIVED:64,65"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("exam_derivation.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.DERIVATION_TIMEOUT
    diff = rr.diff_sides("exam-derivation", {"facts": {"publish": "ABSENT"}},
                         {"facts": {"publish_gap": "EXAM_CASE_UNDERIVABLE:CASE_A:BRECHA_ANOTADA"}})
    assert diff["changed"] == ["publish", "publish_gap"]


def test_exam_contract_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0931: the side's code decides; the tool runs isolated, no token."""
    assert "exam-contract" in rr.KINDS
    assert "exam-contract" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_CONTRACT_DONE",
                                             "facts": {"status": "REHEARSAL_CONTRACT_DONE",
                                                       "t40_detail_free": True}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.contract_side(tmp_path, tmp_path)
    assert value["facts"]["t40_detail_free"] is True
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("exam_contract.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.CONTRACT_TIMEOUT
    diff = rr.diff_sides("exam-contract", {"facts": {"publish": "ABSENT"}},
                         {"facts": {"publish_api_conforming": "PASS"}})
    assert diff["changed"] == ["publish", "publish_api_conforming"]


def test_reference_gate_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0961: the side's code decides; the tool runs isolated, no token."""
    assert "reference-gate" in rr.KINDS
    assert "reference-gate" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
    assert rr.runs_side({"kind": "reference-gate"}, "base") and rr.runs_side({"kind": "reference-gate"}, "ref")
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_REFERENCE_GATE_DONE",
                                             "facts": {"status": "REHEARSAL_REFERENCE_GATE_DONE",
                                                       "pass_publish": "PASS"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.reference_gate_side(tmp_path, tmp_path)
    assert value["facts"]["pass_publish"] == "PASS"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("reference_gate.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.REFERENCE_GATE_TIMEOUT
    diff = rr.diff_sides("reference-gate", {"facts": {"publish_gate": "ABSENT"}},
                         {"facts": {"publish_gate": "PRESENT"}})
    assert diff["changed"] == ["publish_gate"]


def test_t7_remark_validates_like_t7_dry_and_diffs_the_same(repo):
    # CHG-0922: t7-remark is t7-dry after the side's own registry re-mark.
    for raw, code in (({"kind": "t7-remark"}, "REHEARSAL_REQUEST_MISSING"),
                      ({"kind": "t7-remark", "request": "modifica $(id)"}, "REHEARSAL_REQUEST_INVALID")):
        with pytest.raises(rr.Rejected) as exc:
            _case(repo, **raw)
        assert exc.value.code == code
    case = _case(repo, kind="t7-remark", request="modifica SBX-X (ensayo)")
    assert case["request"] == "modifica SBX-X (ensayo)" and "t7-remark" in rr.SELECTOR_KINDS
    base = {"lots": [LOT_DATA], "reuse": {"R1": "EXTEND"}}
    ref = {"lots": [LOT_DATA], "reuse": {"R1": "REUSE_AS_IS"}}
    assert rr.diff_sides("t7-remark", base, ref) == rr.diff_sides("t7-dry", base, ref)


def test_t7_remark_side_stops_when_the_remark_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "execute", lambda *a, **k: {"rc": 1, "stderr_tail": "x", "stdout_tail": ""})
    called = []
    monkeypatch.setattr(rr, "t7_side", lambda *a: called.append(a) or {"facts": {}})
    value = rr.remark_side(tmp_path, {"request": "modifica X"}, "a" * 40, tmp_path)
    assert value["facts"]["status"] == "REHEARSAL_REMARK_FAILED" and called == []


def test_registry_remark_on_a_clone_only_adds_marks(tmp_path):
    # The driver over a shared clone of this repository (never the repo):
    # the current code only ever adds superseded_by marks.
    import subprocess
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(rr.ROOT), str(clone)], check=True)
    head = subprocess.run(["git", "-C", str(rr.ROOT), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(clone), "checkout", "-q", head], check=True)
    out = tmp_path / "remark.json"
    done = subprocess.run([sys.executable, "-I", str(rr.ROOT / "pilot/rehearsal/registry_remark.py"),
                           str(clone), str(out)], cwd=clone, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    facts = json.loads(out.read_text("utf-8"))
    assert facts["status"] == "REMARK_DONE"
    assert facts["other_changes"] is False and facts["marks_removed"] == []


def test_audit_ficha_brecha_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0917: the side's code decides; the tool runs isolated, no token."""
    assert "audit-ficha-brecha" in rr.KINDS
    assert "audit-ficha-brecha" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_AUDIT_FICHA_DONE",
                                             "facts": {"status": "REHEARSAL_AUDIT_FICHA_DONE",
                                                       "published_reports": "UNCHANGED"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.audit_ficha_side(tmp_path, tmp_path)
    assert value["facts"]["published_reports"] == "UNCHANGED"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("audit_ficha_brecha.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.AUDIT_FICHA_TIMEOUT
    diff = rr.diff_sides("audit-ficha-brecha", {"facts": {"published_reports": "ABSENT"}},
                         {"facts": {"published_reports": "UNCHANGED"}})
    assert diff["changed"] == ["published_reports"]


def test_exam_withdrawal_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0919: the side's code decides; the tool runs isolated, no token."""
    assert "exam-withdrawal" in rr.KINDS
    assert "exam-withdrawal" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_WITHDRAWAL_DONE",
                                             "facts": {"status": "REHEARSAL_WITHDRAWAL_DONE",
                                                       "budget_after_owner": 0}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.withdrawal_side(tmp_path, tmp_path)
    assert value["facts"]["budget_after_owner"] == 0
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("exam_withdrawal.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.WITHDRAWAL_TIMEOUT
    diff = rr.diff_sides("exam-withdrawal", {"facts": {"budget_after_owner": 1}},
                         {"facts": {"budget_after_owner": 0}})
    assert diff["changed"] == ["budget_after_owner"]


def test_std_baseline_validates_its_target_and_runs_both_sides_without_secrets(repo, monkeypatch, tmp_path):
    """CHG-0936: the target is a commit of this repository (never a fork or a
    commit on no branch); the side's tools measure it, isolated, no token."""
    assert "std-baseline" in rr.KINDS and "std-baseline" in rr.JSX_KINDS
    assert "std-baseline" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    for request, code in (("", "REHEARSAL_TARGET_MISSING"), ("someone:x", "REHEARSAL_TARGET_FORK"),
                          (repo["dangling"], "REHEARSAL_TARGET_NOT_IN_REPO")):
        with pytest.raises(rr.Rejected) as exc:
            _case(repo, kind="std-baseline", request=request)
        assert exc.value.code == code
    case = _case(repo, kind="std-baseline", request=repo["feature"][:12])
    assert case["request"] == repo["feature"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[5]).write_text(json.dumps({"status": "REHEARSAL_STD_BASELINE_DONE",
                                             "facts": {"status": "REHEARSAL_STD_BASELINE_DONE",
                                                       "verdict": "PASS"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.std_baseline_side(tmp_path, case, tmp_path)
    assert value["facts"]["verdict"] == "PASS"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("std_baseline.py")
    assert seen["argv"][4] == repo["feature"]
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.STD_BASELINE_TIMEOUT
    diff = rr.diff_sides("std-baseline", {"facts": {"verdict": "FAIL", "parser": "ABSENT"}},
                         {"facts": {"verdict": "PASS", "parser": "PINNED_5.9.3"}})
    assert diff["changed"] == ["parser", "verdict"]


def test_std_baseline_side_jobs_install_only_the_side_trees_pinned_parser():
    doc = _workflow()
    for name in ("base", "ref"):
        steps = [s for s in doc["jobs"][name]["steps"] if "CHG-0936" in s.get("name", "")]
        assert [s.get("if") for s in steps] == ["steps.prepare.outputs.jsx == 'true'"] * 2
        run = steps[1]["run"]
        assert 'cd "$RUNNER_TEMP/side/standards/tools/jsx"' in run and "npm ci --ignore-scripts" in run
        assert "secrets." not in json.dumps(steps)


def test_ficha_decision_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0952: the brake with real cases; the side's code decides, no token."""
    assert "ficha-decision" in rr.KINDS
    assert "ficha-decision" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
    assert rr.runs_side({"kind": "ficha-decision"}, "base") and rr.runs_side({"kind": "ficha-decision"}, "ref")
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_FICHA_DECISION_DONE",
                                             "facts": {"status": "REHEARSAL_FICHA_DECISION_DONE",
                                                       "saly_decision_stop": True}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.ficha_decision_side(tmp_path, tmp_path)
    assert value["facts"]["saly_decision_stop"] is True
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("ficha_decision.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.FICHA_DECISION_TIMEOUT
    diff = rr.diff_sides("ficha-decision", {"facts": {"saly_decision_stop": False}}, value)
    assert diff["changed"] == ["saly_decision_stop"]


def test_ficha_decision_cases_are_real_requests():
    """CHG-0952: the texts come from the real requests (rule 8); only the
    resolved value is synthetic, and it never leaves the disposable clone."""
    spec = json.loads((Path(rr.__file__).with_name("fixtures") / "ficha_decision" / "cases.json")
                      .read_text("utf-8"))
    root = Path(rr.__file__).resolve().parents[2]
    for case in (spec["blocked"], spec["clear"]):
        assert (root / "pilot/runs" / case["source_request"] / "request.md").is_file()
        assert not (root / "pilot/runs" / case["slug"]).exists()
    assert spec["blocked"]["source_request"] == "req-1323"
    # The ficha req-1323 pinned (rule 8, CHG-0956), never the live one (v6).
    from analysis.host import req1323_ficha
    pinned = req1323_ficha.fixtures().parents[1]
    policies = json.loads((pinned / spec["blocked"]["fixture"] / spec["resolve"]["file"]).read_text("utf-8"))
    row = [p for p in policies["policy_objects"] if p.get("policy_code") == spec["resolve"]["policy_code"]]
    assert row and str(row[0]["parameters"][spec["resolve"]["key"]]).startswith("PENDIENTE")


# ------------------------------------------------- CHG-0953: pinned main for T7

def test_t7_case_may_pin_its_main_to_a_commit_on_main(repo):
    case = rr.build_case(repo["path"], {"kind": "t7-remark", "ref": "lf/feature",
                                        "request": "modifica SBX-X", "main": repo["main1"]})
    assert case["main_sha"] == repo["main1"]
    assert rr.build_case(repo["path"], {"kind": "t7-dry", "ref": "lf/feature",
                                        "request": "modifica SBX-X"})["main_sha"] == ""
    with pytest.raises(rr.Rejected, match="REHEARSAL_BASE_NOT_ON_MAIN"):
        rr.build_case(repo["path"], {"kind": "t7-dry", "ref": "lf/feature",
                                     "request": "modifica SBX-X", "main": repo["feature"]})
    with pytest.raises(rr.Rejected, match="REHEARSAL_MAIN_NOT_APPLICABLE"):
        _case(repo, main=repo["main1"])


def test_side_t7_sees_the_pinned_main_and_it_is_put_back(repo, tmp_path, monkeypatch):
    clone = repo["path"]
    live = _git(clone, "rev-parse", rr.MAIN_REF)
    seen = []

    def fake_t7(tree, case, sha):
        seen.append(_git(tree, "rev-parse", rr.MAIN_REF))
        return {"status": "T7_DONE", "facts": {"status": "T7_DONE"}}

    monkeypatch.setattr(rr, "t7_side", fake_t7)
    for main, expected in ((repo["main1"], repo["main1"]), ("", live)):
        case = {"id": "c", "kind": "t7-dry", "base_sha": repo["main1"], "ref_sha": repo["feature"],
                "request": "modifica SBX-X", "main_sha": main}
        monkeypatch.setenv("REHEARSAL_CASE", json.dumps(case))
        out = tmp_path / f"side-{bool(main)}.json"
        args = type("A", (), {"tree": str(clone), "out": str(out), "label": "ref"})()
        assert rr.cmd_side(args) == 0
        assert seen[-1] == expected
        assert json.loads(out.read_text())["facts"]["main"] == (main or "LIVE")
        assert _git(clone, "rev-parse", rr.MAIN_REF) == live   # put back


def test_remark_login_case_is_pinned_to_the_main_it_was_recorded_on():
    """CHG-0953: the known result of 10/12 was recorded on main ca345b9 (the
    case's base, just before the ref merged); later main changed a declared
    dependency of SBX-B2B-LOGIN and the live attestation drifted."""
    rows = json.loads(rr.SELF_TEST.read_text("utf-8"))["cases"]
    case = next(r for r in rows if r["id"] == "t7-remark-login")
    assert case["main"] == case["base"]
    assert {r["id"] for r in rows if r.get("main")} == {"t7-remark-login"}


def test_technical_profile_runs_both_sides_in_the_side_jobs_without_secrets(monkeypatch, tmp_path):
    """CHG-0954: D15 with real cases; the side's code decides, no token."""
    assert "technical-profile" in rr.KINDS
    assert "technical-profile" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
    assert (rr.runs_side({"kind": "technical-profile"}, "base")
            and rr.runs_side({"kind": "technical-profile"}, "ref"))
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_TECHNICAL_PROFILE_DONE",
                                             "facts": {"status": "REHEARSAL_TECHNICAL_PROFILE_DONE",
                                                       "absent_decision_stop": True}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.technical_profile_side(tmp_path, tmp_path)
    assert value["facts"]["absent_decision_stop"] is True
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("technical_profile.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.TECHNICAL_PROFILE_TIMEOUT
    diff = rr.diff_sides("technical-profile", {"facts": {"absent_decision_stop": False}}, value)
    assert diff["changed"] == ["absent_decision_stop"]


def test_technical_profile_cases_are_real_requests():
    """CHG-0954: req-1201 is a real request admitted before D15 (no pin in its
    receipt); the new requests reuse its text; main is a pinned commit."""
    spec = json.loads((Path(rr.__file__).with_name("fixtures") / "technical_profile" / "cases.json")
                      .read_text("utf-8"))
    root = Path(rr.__file__).resolve().parents[2]
    folder = root / "pilot/runs" / spec["historical"]["request"]
    assert (folder / "analysis.json").is_file()
    assert "technical_profile" not in json.loads((folder / "reuse_assessment.json").read_text("utf-8"))
    for case in (spec["new"], spec["absent"]):
        assert case["source_request"] == spec["historical"]["request"]
        assert not (root / "pilot/runs" / case["slug"]).exists()
    assert rr.SHA40.fullmatch(spec["main"])
    assert spec["profile"] == "analysis/profile/sandbox_technical_profile_v1.json"


def test_ficha_deferred_runs_both_sides_with_the_selector_without_secrets(monkeypatch, tmp_path):
    """Owner decision 14/12/2026: deferred ficha items with real cases; the
    side's code decides, no token; lot planning needs the disposable selector."""
    assert "ficha-deferred" in rr.KINDS and "ficha-deferred" in rr.SELECTOR_KINDS
    assert "ficha-deferred" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS
    assert (rr.runs_side({"kind": "ficha-deferred"}, "base")
            and rr.runs_side({"kind": "ficha-deferred"}, "ref"))
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_FICHA_DEFERRED_DONE",
                                             "facts": {"status": "REHEARSAL_FICHA_DEFERRED_DONE",
                                                       "deferred_mfa_decisions": []}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.ficha_deferred_side(tmp_path, tmp_path)
    assert value["facts"]["deferred_mfa_decisions"] == []
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("ficha_deferred.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.FICHA_DEFERRED_TIMEOUT
    diff = rr.diff_sides("ficha-deferred", {"facts": {"deferred_mfa_decisions": ["X"]}}, value)
    assert diff["changed"] == ["deferred_mfa_decisions"]


def test_ficha_deferred_cases_are_real_requests_and_never_touch_the_repository_ficha():
    """The ficha of req-1323 and req-1201 are real; the deferral exists only in
    the fixture (applied in the disposable clone); the new slugs are unused."""
    spec = json.loads((Path(rr.__file__).with_name("fixtures") / "ficha_deferred" / "cases.json")
                      .read_text("utf-8"))
    root = Path(rr.__file__).resolve().parents[2]
    for request in (spec["source_request"], spec["clear"]["source_request"], spec["historical"]["request"]):
        assert (root / "pilot/runs" / request / "request.md").is_file()
    for slug in spec["slugs"].values():
        assert not (root / "pilot/runs" / slug).exists()
    # The ficha req-1323 pinned (rule 8, CHG-0956) has no deferral: it exists
    # only in the fixture.
    from analysis.host import req1323_ficha
    pinned = req1323_ficha.fixtures().parents[1]
    asof = json.loads((pinned / spec["fixture"] / "decision_asof.json").read_text("utf-8"))
    assert "deferred" not in asof
    assert rr.SHA40.fullmatch(spec["main"])
    from analysis.host import deferred_items
    assert deferred_items._entry_problems(spec["deferral"], spec["deferral"]["code"].split(":")[1]) == []


def test_ficha_deferred_never_touches_the_repository_ficha(tmp_path):
    """What the rehearsal does (defer and resolve) changes only the clone it is
    given: here a disposable repository with the ficha req-1323 pinned."""
    import hashlib
    import shutil
    from analysis.host import req1323_ficha
    import ficha_deferred as fdef

    def digest(folder):
        # CHG-1064: a ficha folder may hold subfolders (mockups/, CHG-1062);
        # every file counts, by its path inside the ficha.
        return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(folder.rglob("*")) if f.is_file()}

    live = ROOT / fdef.SPEC["fixture"]
    before = digest(live)
    repo = tmp_path / "clone"
    shutil.copytree(req1323_ficha.fixtures().parents[1] / fdef.SPEC["fixture"], repo / fdef.SPEC["fixture"])
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    fdef.commit(repo, "ficha fijada por req-1323")
    fdef.defer(repo)
    fdef.resolve(repo)
    asof = json.loads((repo / fdef.SPEC["fixture"] / "decision_asof.json").read_text("utf-8"))
    assert [d["code"] for d in asof["deferred"]] == [fdef.SPEC["deferral"]["code"]]
    assert fdef.git(repo, "rev-list", "--count", "HEAD") == "3"
    assert digest(live) == before


def test_native_precheck_runs_in_the_examiner_job_without_secrets(monkeypatch, tmp_path):
    """CHG-0963: the side's precheck runs the lot's visible commands, so it
    needs the examiner's environment; isolated, no token."""
    assert "native-precheck" in rr.KINDS and "native-precheck" in rr.PRECHECK_KINDS
    assert "native-precheck" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
    assert rr.runs_side({"kind": "native-precheck"}, "base")
    assert "native-precheck" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_NATIVE_PRECHECK_DONE",
                                             "facts": {"status": "REHEARSAL_NATIVE_PRECHECK_DONE",
                                                       "spotless_status": "FAIL"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.precheck_side(tmp_path, tmp_path)
    assert value["facts"]["spotless_status"] == "FAIL"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("precheck_rehearsal.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.PRECHECK_TIMEOUT
    diff = rr.diff_sides("native-precheck", {"facts": {"precheck": "ABSENT"}},
                         {"facts": {"precheck": "PRESENT"}})
    assert diff["changed"] == ["precheck"]


def test_plan_sends_native_precheck_to_the_examiner_job_only(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    case = {"id": "dispatch", "kind": "native-precheck", "base_sha": "a" * 40, "ref_sha": "b" * 40}
    monkeypatch.setattr(rr, "plan", lambda root, env: [case])
    assert rr.cmd_plan(None) == 0
    text = out.read_text()
    outputs = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert json.loads(outputs["examiner_cases"]) == [case]
    assert json.loads(outputs["side_cases"]) == [] and json.loads(outputs["chromium_cases"]) == []


def test_retire_trigger_runs_on_the_sides_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-0965: the E2 retire trigger and the stage watchdog on req-1338's
    real events; the generic side jobs, only the job's read-only token."""
    assert "retire-trigger" in rr.KINDS
    assert "retire-trigger" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                                    + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "retire-trigger"}, "base")
    assert "retire-trigger" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_RETIRE_TRIGGER_DONE",
                                             "facts": {"status": "REHEARSAL_RETIRE_TRIGGER_DONE",
                                                       "trigger": "PRESENT"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.retire_trigger_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["trigger"] == "PRESENT"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("retire_trigger_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.RETIRE_TRIGGER_TIMEOUT
    diff = rr.diff_sides("retire-trigger", {"facts": {"trigger": "ABSENT"}},
                         {"facts": {"trigger": "PRESENT"}})
    assert diff["changed"] == ["trigger"]


def test_retire_trigger_replay_hides_the_future_and_never_writes():
    """CHG-0965: the replay shows GitHub as of a past moment and records writes."""
    import retire_trigger_rehearsal as rt
    from datetime import datetime, timezone

    calls = []

    class Real:
        def api(self, method, path, body=None):
            calls.append((method, path))
            assert method == "GET"
            if path.startswith("/actions/workflows/chain-lots.yml/runs"):
                return {"workflow_runs": [
                    {"id": 1, "created_at": "2026-12-14T19:00:00Z", "run_started_at": "2026-12-14T19:00:01Z",
                     "updated_at": "2026-12-14T19:30:00Z", "status": "completed", "conclusion": "success"},
                    {"id": 2, "created_at": "2026-12-14T19:40:00Z", "run_started_at": "2026-12-14T19:40:01Z",
                     "updated_at": "2026-12-14T19:41:00Z", "status": "completed", "conclusion": "success"}]}
            if path.startswith("/pulls?"):
                assert "page=1" in path and "direction=desc" in path
                return [{"number": 7, "created_at": "2026-12-14T18:00:00Z", "closed_at": "2026-12-14T19:50:00Z",
                         "state": "closed", "merged_at": None},
                        {"number": 8, "created_at": "2026-12-14T19:45:00Z", "state": "open"}]
            if "/check-runs" in path:
                return {"check_runs": [{"id": 3, "name": "rehearse", "started_at": "2026-12-14T19:10:00Z",
                                        "completed_at": "2026-12-14T19:25:00Z", "status": "completed",
                                        "conclusion": "failure"}]}
            return {}

    upper = datetime(2026, 12, 14, 19, 35, tzinfo=timezone.utc)
    replay = rt.Replay(Real(), upper)
    replay.as_of = datetime(2026, 12, 14, 19, 20, tzinfo=timezone.utc)
    runs = replay.api("GET", "/actions/workflows/chain-lots.yml/runs?status=in_progress&per_page=1")
    assert [(r["id"], r["status"], r["conclusion"]) for r in runs["workflow_runs"]] == [(1, "in_progress", None)]
    assert "status=" not in calls[-1][1] and "created=%3C%3D2026-12-14T19:35:00Z" in calls[-1][1]
    pulls = replay.api("GET", "/pulls?state=all&per_page=100")
    assert [(p["number"], p["state"]) for p in pulls] == [(7, "open")]
    checks = replay.api("GET", "/commits/" + "a" * 40 + "/check-runs?per_page=100")["check_runs"]
    assert checks[0]["status"] == "in_progress" and checks[0]["conclusion"] is None
    assert replay.api("POST", "/issues/1/comments", {"body": "x"}) == {}
    assert replay.writes == [{"method": "POST", "path": "/issues/1/comments", "body": {"body": "x"}}]
    assert all(method == "GET" for method, _ in calls)
    before = len(calls)
    replay.api("GET", "/pulls?state=all&per_page=100")
    assert len(calls) == before          # cached: the replay reads each path once


def test_blocked_lot_runs_on_the_sides_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-0966: the Worker gates and the sweep's R1 recovery for the real lots
    of BLOCKED requests; the generic side jobs, only the job's read-only token."""
    assert "blocked-lot" in rr.KINDS
    assert "blocked-lot" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                                 + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "blocked-lot"}, "base")
    assert "blocked-lot" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_BLOCKED_LOT_DONE",
                                             "facts": {"status": "REHEARSAL_BLOCKED_LOT_DONE",
                                                       "lot_gate": "PRESENT"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.blocked_lot_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["lot_gate"] == "PRESENT"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("blocked_lot_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.BLOCKED_LOT_TIMEOUT
    diff = rr.diff_sides("blocked-lot", {"facts": {"lot_gate": "ABSENT"}}, {"facts": {"lot_gate": "PRESENT"}})
    assert diff["changed"] == ["lot_gate"]


def test_blocked_lot_rehearsal_never_sends_a_dispatch(tmp_path):
    """The R1 command runner of the driver records the Worker dispatch and
    refuses any command it does not know."""
    source = (ROOT / "pilot/rehearsal/blocked_lot_rehearsal.py").read_text("utf-8")
    runner = source.split("    def run(*args):", 1)[1].split("\n    def api", 1)[0]
    assert 'dispatched.append(' in runner and 'raise RuntimeError("REHEARSAL_UNEXPECTED_COMMAND")' in runner
    assert "subprocess" not in runner and "gh" not in runner.replace('"gh", "workflow", "run"', "")


def test_write_scope_runs_on_the_sides_with_the_selector(monkeypatch, tmp_path):
    """CHG-0967: the side's T7 plans lots (disposable selector), offline."""
    assert "write-scope" in rr.KINDS and "write-scope" in rr.SELECTOR_KINDS
    assert "write-scope" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.PRECHECK_KINDS
    assert rr.runs_side({"kind": "write-scope"}, "base") and rr.runs_side({"kind": "write-scope"}, "ref")
    assert "write-scope" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_WRITE_SCOPE_DONE",
                                             "facts": {"status": "REHEARSAL_WRITE_SCOPE_DONE",
                                                       "saly_decision_stop": True}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.write_scope_side(tmp_path, tmp_path)
    assert value["facts"]["saly_decision_stop"] is True
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("write_scope_rehearsal.py")
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.WRITE_SCOPE_TIMEOUT
    diff = rr.diff_sides("write-scope", {"facts": {"saly_decision_stop": False}},
                         {"facts": {"saly_decision_stop": True}})
    assert diff["changed"] == ["saly_decision_stop"]


def test_write_scope_rehearsal_changes_fichas_and_profile_only_in_the_clone():
    source = (ROOT / "pilot/rehearsal/write_scope_rehearsal.py").read_text("utf-8")
    assert "repo = clone(tree, work)" in source and "tree_clean" in source
    for write in ("profile.write_bytes(", "write_json(folder / name"):
        assert write in source
    assert "GH_TOKEN" not in source and "api.github.com" not in source


def test_variant_path_runs_in_the_examiner_job_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-0984: the whole path of a registration variant needs the examiner's
    environment (publish_exam with a synthetic exam) and reads GitHub with the
    job's read-only token only (examiner job, this kind alone)."""
    assert "variant-path" in rr.KINDS and "variant-path" in rr.VARIANT_PATH_KINDS
    assert "variant-path" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                                  + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "variant-path"}, "base") and rr.runs_side({"kind": "variant-path"}, "ref")
    workflow = _workflow()
    assert "variant-path" in workflow[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    step = next(s for s in workflow["jobs"]["examiner"]["steps"] if "route_rehearsal.py side" in s.get("run", ""))
    assert step["env"]["GH_TOKEN"] == ("${{ (matrix.case.kind == 'variant-path' || matrix.case.kind == "
                                       "'rule-coverage') && github.token || '' }}")
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_VARIANT_PATH_DONE",
                                             "facts": {"status": "REHEARSAL_VARIANT_PATH_DONE",
                                                       "reached": "10_retiro_E2"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.variant_path_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["reached"] == "10_retiro_E2"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("variant_path_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.VARIANT_PATH_TIMEOUT
    diff = rr.diff_sides("variant-path", {"facts": {"reached": "2_brief"}}, {"facts": {"reached": "10_retiro_E2"}})
    assert diff["changed"] == ["reached"]
    case = {"id": "dispatch", "kind": "variant-path", "base_sha": "a" * 40, "ref_sha": "b" * 40}
    monkeypatch.setattr(rr, "plan", lambda root, env: [case])
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    rr.cmd_plan(None)
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    assert json.loads(outputs["examiner_cases"]) == [case] and json.loads(outputs["side_cases"]) == []


def test_rule_coverage_runs_in_the_examiner_job_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-0937: the per-rule coverage of a new exam (publish_exam with a
    synthetic exam, the T40) runs in the examiner job, like variant-path,
    with only the job's read-only token."""
    assert "rule-coverage" in rr.KINDS and "rule-coverage" in rr.VARIANT_PATH_KINDS
    assert "rule-coverage" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_RULE_COVERAGE_DONE",
                                             "facts": {"status": "REHEARSAL_RULE_COVERAGE_DONE",
                                                       "reached": "5_publicados"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.rule_coverage_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["reached"] == "5_publicados"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("exam_rule_coverage_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    diff = rr.diff_sides("rule-coverage", {"facts": {"reached": "1_brief"}}, {"facts": {"reached": "5_publicados"}})
    assert diff["changed"] == ["reached"]


def test_rule_coverage_rehearsal_never_reads_a_real_exam():
    """Rule 4: the variant's real exam files are removed from the clone by
    their names (never opened); "age" is a copy of what the synthetic exam wrote."""
    source = (ROOT / "pilot/rehearsal/exam_rule_coverage_rehearsal.py").read_text("utf-8")
    remove = source.split("def before_the_exam", 1)[1].split("\ndef ", 1)[0]
    assert "(work / rel).unlink()" in remove and "read_" not in remove.split("implemented", 1)[0]
    assert "encrypt_roundtrip" in source and "decrypt" not in source


def test_variant_path_rehearsal_never_sends_a_write():
    """The CP3.6 runner of the driver lets only GETs through (gh api <path>)
    and records every other gh command; no push, no fetch."""
    source = (ROOT / "pilot/rehearsal/variant_path_rehearsal.py").read_text("utf-8")
    runner = source.split("    def fake_run(*argv, **kw):", 1)[1].split("\n    def fake_draft", 1)[0]
    assert 'if argv[:2] == ("gh", "api") and len(argv) == 3:' in runner
    assert "calls.append(list(argv))" in runner and 'raise RuntimeError("REHEARSAL_NO_REMOTE")' in runner
    assert '"git", "push"' in runner


def test_early_t40_runs_on_the_sides_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-1018: the early T40 of a registration draft (CHG-1017) on req-1364's
    real draft; the generic side jobs, only the job's read-only token."""
    assert "early-t40" in rr.KINDS
    assert "early-t40" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                               + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "early-t40"}, "base")
    assert "early-t40" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_EARLY_T40_DONE",
                                             "facts": {"status": "REHEARSAL_EARLY_T40_DONE",
                                                       "early": "PRESENT"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.early_t40_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["early"] == "PRESENT"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("early_t40_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.EARLY_T40_TIMEOUT
    diff = rr.diff_sides("early-t40", {"facts": {"early": "ABSENT"}}, {"facts": {"early": "PRESENT"}})
    assert diff["changed"] == ["early"]


def test_early_t40_replay_sees_the_first_attempt_and_never_sends():
    """A run approved later is seen as its first attempt (action_required, no
    job); a write is recorded, never sent."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "early_t40_rehearsal", ROOT / "pilot/rehearsal/early_t40_rehearsal.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    from datetime import datetime, timezone
    calls = []

    class Real:
        def api(self, method, path, body=None):
            assert method == "GET"
            calls.append(path)
            if path.endswith("/attempts/1"):
                return {"id": 7, "run_attempt": 1, "status": "completed",
                        "conclusion": "action_required", "created_at": "2026-12-15T15:09:02Z",
                        "run_started_at": "2026-12-15T15:09:02Z",
                        "updated_at": "2026-12-15T15:09:02Z"}
            return {"workflow_runs": [{"id": 7, "run_attempt": 2, "status": "completed",
                                       "conclusion": "success", "created_at": "2026-12-15T15:09:02Z",
                                       "run_started_at": "2026-12-15T15:15:44Z",
                                       "updated_at": "2026-12-15T15:21:04Z"}]}

    replay = tool.Replay(Real(), datetime(2026, 12, 15, 15, 9, 10, tzinfo=timezone.utc))
    rows = replay.api("GET", "/actions/runs?head_sha=" + "d" * 40 + "&status=action_required")
    assert [(r["id"], r["status"], r["conclusion"]) for r in rows["workflow_runs"]] == [
        (7, "completed", "action_required")]
    assert "created=%3C%3D2026-12-15T15:09:10Z" in calls[0]       # nothing created later
    replay.deleted.add(7)
    assert replay.api("GET", "/actions/workflows/exam-rehearsal.yml/runs?head_sha=x")["workflow_runs"] == []
    before = len(calls)
    replay.api("POST", "/actions/runs/7/approve", {})
    assert len(calls) == before and replay.writes == [
        {"method": "POST", "path": "/actions/runs/7/approve", "body": {}}]


def test_early_t40_ci_copy_stays_while_a_step_runs_only_on_pull_request(tmp_path):
    """Owner, 17/12: the CI's pull_request copy of a registration draft may be
    deleted only if the CI dispatched by CP3.6 runs everything it runs. The
    repository's ci.yml keeps C9's classification step for pull_request only,
    so the copy stays; the rehearsal proves it on req-1364 (ci_copy_*)."""
    import importlib.util
    import yaml
    spec = importlib.util.spec_from_file_location(
        "early_t40_rehearsal_ci", Path(__file__).with_name("early_t40_rehearsal.py"))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    repo_ci = yaml.safe_load((Path(__file__).resolve().parents[2]
                              / ".github/workflows/ci.yml").read_text("utf-8"))
    only = tool.pull_request_only(repo_ci)
    assert "estándares (catálogo y checks) › Circuito C9: clasificación y versiones (solo PR)" in only
    assert not any(item.startswith("Hand off") or item.startswith("Wake") for item in only)
    synthetic = {"jobs": {
        "a": {"name": "A", "if": "github.event_name == 'pull_request'", "steps": []},
        "b": {"steps": [{"name": "both", "if": "github.event_name == 'pull_request' || "
                                               "github.event_name == 'workflow_dispatch'"},
                        {"name": "pr", "if": "github.event_name == 'pull_request'"},
                        {"run": "echo", "if": "github.event_name == 'push'"}]}}}
    assert tool.pull_request_only(synthetic) == ["A", "b › pr"]


# ------------------------------------------------- CHG-1032: shadow-proposal

import shadow_rehearsal as sr  # noqa: E402

SHADOW_TASK = "req1338backend2"
SHADOW_COMMIT = "0e1e1e43c8e83891d6973d65040bbfed3beb7d06"


def test_shadow_proposal_runs_in_the_examiner_job_without_secrets(monkeypatch, tmp_path):
    """CHG-1032: the shadow's precheck runs the lot's visible commands (the
    examiner's environment), isolated, with no token, closed facts."""
    assert "shadow-proposal" in rr.KINDS and "shadow-proposal" in rr.PRECHECK_KINDS
    assert "shadow-proposal" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
    assert "shadow-proposal" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_SHADOW_PROPOSAL_DONE",
                                             "facts": {"status": "REHEARSAL_SHADOW_PROPOSAL_DONE",
                                                       "exam_leg": sr.EXAM_LEG}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("GH_TOKEN", "x")
    value = rr.shadow_side(tmp_path, {"request": f"{SHADOW_TASK} {SHADOW_COMMIT}"}, tmp_path)
    assert value["facts"]["exam_leg"] == "PENDIENTE_DECISION_OWNER"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("shadow_rehearsal.py")
    assert seen["argv"][5:] == [SHADOW_TASK, SHADOW_COMMIT]
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.SHADOW_TIMEOUT < 25 * 60   # inside the examiner step's 25 min
    diff = rr.diff_sides("shadow-proposal", {"facts": {"shadow_support": "ABSENT"}},
                         {"facts": {"shadow_support": "PRESENT"}})
    assert diff["changed"] == ["shadow_support"]


def test_plan_sends_shadow_proposal_to_the_examiner_job_only(monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    case = {"id": "dispatch", "kind": "shadow-proposal", "base_sha": "a" * 40, "ref_sha": "b" * 40,
            "request": f"{SHADOW_TASK} {SHADOW_COMMIT}"}
    monkeypatch.setattr(rr, "plan", lambda root, env: [case])
    assert rr.cmd_plan(None) == 0
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    assert json.loads(outputs["examiner_cases"]) == [case]
    assert json.loads(outputs["side_cases"]) == [] and json.loads(outputs["chromium_cases"]) == []


@pytest.mark.parametrize("request_text, code", [
    ("", "REHEARSAL_REQUEST_MISSING"),
    (SHADOW_TASK, "REHEARSAL_REQUEST_INVALID"),
    (f"{SHADOW_TASK} {SHADOW_COMMIT[:12]}", "REHEARSAL_REQUEST_INVALID"),
    (f"../x {SHADOW_COMMIT}", "REHEARSAL_REQUEST_INVALID"),
    (f"{SHADOW_TASK} {SHADOW_COMMIT} extra", "REHEARSAL_REQUEST_INVALID"),
    (f"{SHADOW_TASK};id {SHADOW_COMMIT}", "REHEARSAL_REQUEST_INVALID"),
])
def test_shadow_request_is_a_task_and_a_full_commit(repo, request_text, code):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, kind="shadow-proposal", request=request_text)
    assert exc.value.code == code


def test_shadow_request_is_normalized(repo):
    case = _case(repo, kind="shadow-proposal", request=f"  {SHADOW_TASK}   {SHADOW_COMMIT} ")
    assert case["request"] == f"{SHADOW_TASK} {SHADOW_COMMIT}"


@pytest.mark.parametrize("pattern, value, hit", [
    ("lf/native-proposal/**", "lf/native-proposal/req1x", True),
    ("lf/native-proposal/**", "lf/shadow-proposal/req1x", False),
    ("lf/*", "lf/shadow-proposal/req1x", False),
    ("lf/**", "lf/shadow-proposal/req1x", True),
    ("**", "lf/shadow-proposal/req1x", True),
    ("main", "main", True),
    ("pilot/native_proposals/*.json", "pilot/native_proposals/req1x.json", True),
])
def test_shadow_trigger_globs_follow_github(pattern, value, hit):
    assert sr._glob(pattern, value) is hit


def test_shadow_trigger_filters_negation_and_paths(tmp_path):
    flows = tmp_path / "wf"
    flows.mkdir()
    (flows / "neg.yml").write_text("on:\n  push:\n    branches: ['lf/**', '!lf/shadow-proposal/**']\n")
    (flows / "all.yml").write_text("on: push\n")
    (flows / "tags.yml").write_text("on:\n  push:\n    tags: ['v*']\n")
    (flows / "ign.yml").write_text("on:\n  push:\n    branches-ignore: ['lf/shadow-proposal/**']\n")
    (flows / "paths.yml").write_text("on:\n  push:\n    paths: ['frontend/**']\n")
    (flows / "list.yml").write_text("on: [push, pull_request]\n")
    branch, path = "lf/shadow-proposal/req1x", "pilot/native_proposals/req1x.json"
    assert sr.push_triggers(flows, branch, path) == ["all.yml", "list.yml"]


def test_no_workflow_of_the_repository_reacts_to_a_shadow_branch():
    """CHG-1032 (#1454 §5): nothing reacts to lf/shadow-proposal/* (not the
    Worker trigger nor the push guard it runs, not the precheck); the real
    lane's branches still fire their own trigger (control)."""
    flows, path = ROOT / ".github/workflows", sr.envelope_path("req1x")
    assert sr.push_triggers(flows, "lf/shadow-proposal/req1x", path) == []
    assert sr.push_triggers(flows, "lf/native-proposal/req1x", path) == ["worker-native-trigger.yml"]
    assert sr.push_triggers(flows, "lf/native-precheck/req1x", path) == [
        "worker-native-precheck-trigger.yml"]


class _FakeAssignment:
    FILE = "programmer_assignment.json"

    @staticmethod
    def assigned_author(task, *, root=None):
        return "GPT_NATIVE"


def _fake_precheck(assignment, calls):
    """The side's precheck as far as the shadow needs it: the author check
    reads the assignment module at call time, as native_precheck does."""
    class Side:
        @staticmethod
        def run(control, source, proposal, private, task, run_id, sha):
            envelope = json.loads((proposal / sr.envelope_path(task)).read_text())
            assigned = assignment.assigned_author(task, root=control)
            calls.append({"assigned": assigned, "author": envelope["author"], "sha": sha})
            report = {"status": "FAIL", "error": None, "charged": False, "attempt_registered": False,
                      "hidden_exam": "NOT_RUN", "envelope": {"status": "NOT_RUN"},
                      "reuse_gate": {"status": "NOT_RUN"}, "rule_gate": {"status": "NOT_RUN", "violations": []},
                      "worker_visible": {"status": "NOT_RUN"}, "commands": []}
            if envelope["author"] != assigned:
                report["envelope"] = {"status": "FAIL", "reason": "NATIVE_AUTHOR_MISMATCH"}
                return report
            private.mkdir(parents=True)
            report.update(status="PASS", envelope={"status": "PASS", "reason": "ENVELOPE_AND_SCOPE_VALID"},
                          reuse_gate={"status": "PASS"},
                          rule_gate={"status": "PASS", "violations": []},
                          worker_visible={"status": "PASS"},
                          commands=[{"name": "backend-package", "status": "PASS",
                                     "stdout": "SHADOW-OUTPUT-NEVER-IN-FACTS", "stderr": ""}])
            return report
    return Side


def _shadow_tree(tmp_path, author):
    tree = tmp_path / "tree"
    tree.mkdir()
    _git(tree, "init", "-q", "-b", "main")
    _git(tree, "config", "user.email", "t@example.invalid")
    _git(tree, "config", "user.name", "t")
    (tree / ".github/workflows").mkdir(parents=True)
    (tree / ".github/workflows/w.yml").write_text("on:\n  push:\n    branches: ['lf/native-proposal/**']\n")
    reg = tree / f"pilot/worker_v08/native_tasks/{SHADOW_TASK}.json"
    reg.parent.mkdir(parents=True)
    (tree / "pilot/runs/req-1338").mkdir(parents=True)
    (tree / "pilot/runs/req-1338/keep.txt").write_text("x\n")
    _git(tree, "add", ".")
    _git(tree, "commit", "-q", "-m", "base")
    base = _git(tree, "rev-parse", "HEAD")
    reg.write_text(json.dumps({"task_spec": {"base_head_sha": base}}))
    _git(tree, "add", ".")
    _git(tree, "commit", "-q", "-m", "registration")
    env = tree / sr.envelope_path(SHADOW_TASK)
    env.parent.mkdir(parents=True)
    env.write_text(json.dumps({"author": author, "proposal": {"patch": "SHADOW-PATCH-NEVER-IN-FACTS"},
                               "proposal_sha256": "0" * 64, "task_pack_sha256": "1" * 64}))
    _git(tree, "add", ".")
    _git(tree, "commit", "-q", "-m", "envelope")
    commit = _git(tree, "rev-parse", "HEAD")
    _git(tree, "reset", "-q", "--hard", "HEAD~1")   # the envelope commit is on no checkout
    return tree, commit


@pytest.mark.parametrize("author, source", [("CLAUDE_NATIVE", "SHADOW"),
                                            ("GPT_NATIVE", "STAND_IN_RELABELED")])
def test_shadow_leg_passes_while_the_real_lane_refuses_it(monkeypatch, tmp_path, author, source):
    tree, commit = _shadow_tree(tmp_path, author)
    calls = []
    monkeypatch.setattr(sr, "load_side", lambda t: (_fake_precheck(_FakeAssignment, calls), _FakeAssignment))
    facts = sr.run(tree, SHADOW_TASK, commit)
    assert facts["status"] == "REHEARSAL_SHADOW_PROPOSAL_DONE"
    assert facts["envelope_source"] == source and facts["real_assignment"] == "GPT_NATIVE"
    # Real lane first: the lot's own assignment refuses it before any command.
    assert facts["real_lane"] == {"status": "FAIL", "envelope": "FAIL",
                                  "envelope_reason": "NATIVE_AUTHOR_MISMATCH", "commands_run": 0}
    assert [c["assigned"] for c in calls] == ["GPT_NATIVE", "CLAUDE_NATIVE"]
    assert all(c["author"] == "CLAUDE_NATIVE" and c["sha"] == commit for c in calls)
    # The patch is undone: the real module is the same after the run.
    assert _FakeAssignment.assigned_author(SHADOW_TASK) == "GPT_NATIVE"
    assert facts["shadow"]["status"] == "PASS" and facts["shadow"]["commands"] == ["backend-package:PASS"]
    assert facts["shadow"]["hidden_exam"] == "NOT_RUN" and facts["shadow"]["charged"] is False
    assert facts["exam_leg"] == "PENDIENTE_DECISION_OWNER"
    assert facts["workflows_on_shadow_branch"] == []
    assert facts["workflows_on_native_branch"] == ["w.yml"]
    assert facts["assignment_files_unchanged"] is True and facts["tree_clean"] is True
    assert facts["attempt_files_left"] == []
    text = json.dumps(facts)
    assert "NEVER-IN-FACTS" not in text   # closed: no output, no patch


def test_shadow_of_a_lot_claude_already_programs_is_refused(monkeypatch, tmp_path):
    tree, commit = _shadow_tree(tmp_path, "CLAUDE_NATIVE")

    class Claude(_FakeAssignment):
        @staticmethod
        def assigned_author(task, *, root=None):
            return "CLAUDE_NATIVE"
    calls = []
    monkeypatch.setattr(sr, "load_side", lambda t: (_fake_precheck(Claude, calls), Claude))
    facts = sr.run(tree, SHADOW_TASK, commit)
    assert facts["status"] == "REHEARSAL_SHADOW_LOT_NOT_GPT" and calls == []


def test_shadow_on_a_side_without_the_assignment_runs_nothing(monkeypatch, tmp_path):
    tree, commit = _shadow_tree(tmp_path, "CLAUDE_NATIVE")
    monkeypatch.setattr(sr, "load_side", lambda t: (None, None))
    facts = sr.run(tree, SHADOW_TASK, commit)
    assert facts["shadow_support"] == "ABSENT" and "shadow" not in facts
    assert facts["status"] == "REHEARSAL_SHADOW_PROPOSAL_DONE" and facts["tree_clean"] is True


def test_shadow_main_reports_errors_as_facts(tmp_path):
    out = tmp_path / "out.json"
    assert sr.main([str(tmp_path), str(out), "BAD TASK", "x"]) == 0
    value = json.loads(out.read_text())
    assert value["status"] == "REHEARSAL_SHADOW_PROPOSAL_ERROR"
    assert value["facts"]["error"].startswith("ValueError:SHADOW_CASE_INVALID")
    assert set(value) == {"status", "facts"}


def test_shadow_self_test_case_pins_the_closed_facts():
    cases = json.loads((ROOT / "pilot/rehearsal/self_test_cases.json").read_text())["cases"]
    [case] = [c for c in cases if c["kind"] == "shadow-proposal"]
    assert case["request"] == f"{SHADOW_TASK} {SHADOW_COMMIT}"
    ref = {e["fact"]: e.get("equals") for e in case["expect"] if e["side"] == "ref"}
    assert ref["exam_leg"] == "PENDIENTE_DECISION_OWNER"
    assert ref["workflows_on_shadow_branch"] == []
    assert ref["envelope_source"] == "STAND_IN_RELABELED"


# ------------------------------------------------- CHG-1200: date, visual, context-split

import context_split_rehearsal as csr  # noqa: E402
import synthetic_visual_spec as svs  # noqa: E402


@pytest.mark.parametrize("raw, code", [
    ({"kind": "registry-diff", "request_date": "2026-12-23T00:00:00Z"}, "REHEARSAL_DATE_NOT_APPLICABLE"),
    ({"kind": "t7-dry", "request": "modifica SBX-X", "request_date": "2026-12-23"}, "REHEARSAL_DATE_INVALID"),
    ({"kind": "t7-dry", "request": "modifica SBX-X", "request_date": "2026-13-01T00:00:00Z"},
     "REHEARSAL_DATE_INVALID"),
    ({"kind": "t7-dry", "request": "modifica SBX-X", "request_date": "$(date)"}, "REHEARSAL_DATE_INVALID"),
    ({"kind": "sweep-dry", "visual_spec": "synthetic"}, "REHEARSAL_VISUAL_NOT_APPLICABLE"),
    ({"kind": "t7-dry", "request": "modifica SBX-X", "visual_spec": "synthetic:13"}, "REHEARSAL_VISUAL_INVALID"),
    ({"kind": "t7-dry", "request": "modifica SBX-X", "visual_spec": "real"}, "REHEARSAL_VISUAL_INVALID"),
    ({"kind": "context-split"}, "REHEARSAL_REQUEST_MISSING"),
    ({"kind": "context-split", "request": "implementa $(id)"}, "REHEARSAL_REQUEST_INVALID"),
])
def test_chg1200_date_visual_and_context_split_rejections(repo, raw, code):
    with pytest.raises(rr.Rejected) as exc:
        _case(repo, **raw)
    assert exc.value.code == code


def test_chg1200_without_the_new_inputs_a_case_is_exactly_as_before(repo):
    """Rule 8: no new key, so every rehearsal already run reproduces the same case and facts."""
    for kind in ("t7-dry", "t7-remark"):
        case = _case(repo, kind=kind, request="modifica SBX-X")
        assert "request_date" not in case and "visual_spec" not in case
    assert rr.T7_DATE == "2026-12-07T00:00:00Z"


def test_chg1200_date_and_visual_reach_the_case(repo):
    case = _case(repo, kind="t7-dry", request="implementa SBX-X", request_date="2026-12-23T00:00:00Z",
                 visual_spec="synthetic")
    assert case["request_date"] == "2026-12-23T00:00:00Z" and case["visual_spec"] == "synthetic"
    now = _case(repo, kind="context-split", request="implementa SBX-X", request_date="now",
                visual_spec="synthetic:10")
    assert rr.REQUEST_DATE.fullmatch(now["request_date"]) and now["visual_spec"] == "synthetic:10"
    assert "context-split" in rr.SELECTOR_KINDS and "context-split" in rr.DATE_KINDS
    env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
           "INPUT_KIND": "context-split", "INPUT_REF": "lf/feature", "INPUT_REQUEST": "implementa SBX-X",
           "INPUT_REQUEST_DATE": "2026-12-23T00:00:00Z", "INPUT_VISUAL_SPEC": "synthetic"}
    [planned] = rr.plan(repo["path"], env)
    assert planned["request_date"] == "2026-12-23T00:00:00Z" and planned["visual_spec"] == "synthetic"


def test_chg1200_workflow_passes_the_new_inputs_through_the_environment():
    doc = _workflow()
    inputs = _on(doc)["workflow_dispatch"]["inputs"]
    assert inputs["request_date"]["default"] == "" and inputs["visual_spec"]["default"] == ""
    env = next(s for s in doc["jobs"]["plan"]["steps"] if s.get("id") == "plan")["env"]
    assert env["INPUT_REQUEST_DATE"] == "${{ inputs.request_date }}"
    assert env["INPUT_VISUAL_SPEC"] == "${{ inputs.visual_spec }}"


def test_chg1200_execute_keeps_whole_matching_lines():
    run = rr.execute([sys.executable, "-c", "import sys\nfor i in range(3000): print('x'*10, file=sys.stderr)\n"
                      "print('T7_CONTEXT_FIT:a:b:1/2:FITS:EXACT', file=sys.stderr)\n"
                      "for i in range(3000): print('y'*10, file=sys.stderr)"],
                     ROOT, rr.clean_env(), keep=rr.T7_ROUTE_LINE)
    assert run["kept_lines"] == ["T7_CONTEXT_FIT:a:b:1/2:FITS:EXACT"]
    assert "kept_lines" not in rr.execute([sys.executable, "-c", "pass"], ROOT, rr.clean_env())


def _ficha_tree(tmp_path):
    for rel in ("analysis/fixtures/sbx_saly_home", "analysis/fixtures/sbx_saly_login"):
        (tmp_path / rel).mkdir(parents=True)
    for name in ("screen_contract.json", "elements.json"):
        (tmp_path / "analysis/fixtures/sbx_saly_home" / name).write_bytes(
            (ROOT / "analysis/fixtures/sbx_saly_home" / name).read_bytes())
    (tmp_path / svs.TEMPLATE).write_bytes((ROOT / svs.TEMPLATE).read_bytes())
    return tmp_path


def _home_codes() -> list:
    elements = json.loads((ROOT / "analysis/fixtures/sbx_saly_home/elements.json").read_text("utf-8"))["elements"]
    return [x["code"] for x in elements if x.get("status", "VIGENTE") == "VIGENTE"]


def test_chg1200_synthetic_visual_spec_is_valid_and_the_login_size(tmp_path):
    from pilot.ux import visual_spec, visual_tests
    tree = _ficha_tree(tmp_path)
    facts = svs.write(tree, "sbx_saly_home", "auto")
    assert facts["status"] == "VISUAL_SYNTHETIC_WRITTEN"
    assert facts["spec_bytes"] >= facts["login_spec_bytes"] == (ROOT / svs.TEMPLATE).stat().st_size
    # CHG-1152: the counts follow the ficha (its VIGENTE elements) and the regions table, not a fixed version.
    table = json.loads(svs.REGIONS.read_text("utf-8"))["fixtures"]["sbx_saly_home"]
    assert facts["regions"] == {name: len(members) for name, members in table.items()}
    assert sum(facts["regions"].values()) == len(_home_codes())
    folder = tree / "analysis/fixtures/sbx_saly_home"
    spec = visual_spec.load(folder / visual_spec.SPEC_FILE)
    contract = json.loads((folder / "screen_contract.json").read_text("utf-8"))["contract"]
    assert visual_spec.validate(spec) == [] and visual_spec.completeness(spec, contract) == []
    assert (tree / visual_tests.ficha_suite_path("sbx_saly_home")).read_text("utf-8") == \
        visual_tests.suite_text(visual_tests.generate(spec))
    # never over a specification the ficha already has
    assert svs.write(tree, "sbx_saly_home", "auto")["status"] == "VISUAL_SPEC_PRESENT"


def test_chg1200_synthetic_visual_spec_fixed_size_and_generic_regions(tmp_path):
    tree = _ficha_tree(tmp_path)
    # 10 per element and view, both themes only for the first element (1 170 with the 38 elements of v2).
    assert svs.write(tree, "sbx_saly_home", "10")["criteria"] == 10 * (6 + 3 * (len(_home_codes()) - 1))
    codes = [f"SBX-Y-EL-{i}" for i in range(9)]
    regions = svs.regions_for("sbx_unknown", codes)
    assert list(regions) == ["HEADER", "MAIN", "SIDEBAR", "OVERLAY"]
    assert [c for members in regions.values() for c in members] == codes
    with pytest.raises(ValueError):
        svs.regions_for("sbx_saly_home", codes)
    assert svs.write(tree, "../x", "auto")["status"] == "VISUAL_SYNTHETIC_FAILED:FIXTURE_INVALID"


def test_chg1152_regions_leave_out_table_codes_an_older_ficha_does_not_have():
    # A self-test pins a tree with the v2 ficha (38 elements): the v3 codes of the table are left out.
    codes = _home_codes()
    v2 = [c for c in codes if c.split("-EL-", 1)[1] not in {
        "PROFILE-THEME-SELECTOR", "CONTEXT-BUTTON", "CONTEXT-DIALOG", "CONTEXT-DIALOG-NOTE",
        "CONTEXT-DIALOG-CORPORATION", "CONTEXT-DIALOG-COMPANY", "CONTEXT-APPLY", "ATTENTION-TOGGLE",
        "ATTENTION-COUNT", "QUICK-TOGGLE", "RECENT-TOGGLE", "SUPPORT-WHATSAPP"}]
    assert len(v2) == 38
    regions = svs.regions_for("sbx_saly_home", v2)
    assert {name: len(members) for name, members in regions.items()} == \
        {"BACKGROUND": 1, "HEADER": 7, "SIDEBAR": 9, "MAIN": 17, "OVERLAY": 4}
    assert sorted(c for members in regions.values() for c in members) == sorted(v2)
    # a region left with no element of the ficha is dropped, never written empty
    only = svs.regions_for("sbx_saly_home", [c for c in v2 if c.endswith(("-EL-LAYOUT", "-EL-HEADING"))])
    assert only == {"BACKGROUND": [v2[0].rsplit("-EL-", 1)[0] + "-EL-LAYOUT"],
                    "MAIN": [v2[0].rsplit("-EL-", 1)[0] + "-EL-HEADING"]}


def test_chg1152_an_element_of_the_ficha_without_a_region_still_fails():
    codes = _home_codes() + ["SBX-SALY-HOME-EL-NOT-IN-THE-TABLE"]
    with pytest.raises(ValueError, match="VISUAL_SYNTHETIC_REGIONS_MISMATCH"):
        svs.regions_for("sbx_saly_home", codes)


def test_chg1200_context_split_picks_the_lots_t7_reports_as_not_fitting():
    lines = ["T7_CONTEXT_FIT:req1frontend4:SOL-003:?/200000:EXCEEDS:LOWER_BOUND:CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE",
             "T7_CONTEXT_FIT:req1frontend4:SOL-004:?/200000:UNMEASURED:LOWER_BOUND:REGISTER_CONTEXT_BLOCK:"
             "CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE",
             "T7_CONTEXT_FIT:req1backend3:SOL-002:82126/200000:FITS:LOWER_BOUND",
             "T7_CONTEXT_FIT:req1backend5:SOL-005:?/200000:UNMEASURED:LOWER_BOUND:T1_AREA_INVALID"]
    assert [m.group(1) for x in lines for m in [csr.EXCEEDS.match(x)] if m] == ["SOL-003", "SOL-004"]


def test_chg1200_context_split_integrates_dependencies_with_stubs(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "keep.java").write_text("class Keep {}\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x")
    lots = {"lots": [{"id": "A", "write_paths": ["keep.java", "new/V4__x.sql", "new/x.bin"]},
                     {"id": "B", "depends_on": ["A"], "write_paths": ["b.tsx"]},
                     {"id": "C", "depends_on": ["B"], "write_paths": ["c.tsx"]}]}
    assert csr.closure(lots, "C") == ["B", "A"]
    completed = csr.integrate(tmp_path, lots, ["A"])
    assert completed["A"]["expected_files"] == ["keep.java", "new/V4__x.sql", "new/x.bin"]
    assert (tmp_path / "keep.java").read_text() == "class Keep {}\n"
    assert (tmp_path / "new/V4__x.sql").read_text().startswith("-- LF rehearsal CHG-1200")
    assert (tmp_path / "new/x.bin").read_text() == ""


def test_chg1200_context_split_facts_are_compact():
    result = {"fixture": "sbx_saly_home", "visual": {"status": "VISUAL_SYNTHETIC_WRITTEN", "per": 7,
                                                     "criteria": 819, "spec_bytes": 1, "login_spec_bytes": 1},
              "legs": {"A": {"t7": {"status": "LOTS_PLANNED", "blocked": "", "date": "d", "lots": ["L"],
                                    "split": [], "lines": ["T7_UX:SATISFIED:X:ENFORCED", "T7_BLOCKED:X"]},
                             "cp36": [{"lot": "L", "mode": "ENFORCED", "verdict": "FITS",
                                       "lines": ["CP36_CONTEXT_FIT:t:L:1/2:FITS:EXACT", "API_CALLS:CP36_CONTEXT_FIT:0"]}],
                             "cp34": [], "applied": []}}}
    facts = csr.facts(result)
    assert facts["A_t7"]["context"] == ["T7_UX:SATISFIED:X:ENFORCED"]
    assert facts["A_cp36"] == [{"lot": "L", "mode": "ENFORCED", "verdict": "FITS",
                                "lines": ["CP36_CONTEXT_FIT:t:L:1/2:FITS:EXACT"]}]
    assert "A_cp34" not in facts and "A_applied" not in facts
    assert rr.diff_sides("context-split", {"facts": facts}, {"facts": facts})["changed"] == []


def test_clean_label_runs_on_the_sides_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-1201: Policy C on an owner's label of a clean PR with no Train,
    replayed on real labels; the generic side jobs, only the job's read token."""
    assert "clean-label" in rr.KINDS
    assert "clean-label" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                                 + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "clean-label"}, "base")
    assert "clean-label" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_CLEAN_LABEL_DONE",
                                             "facts": {"status": "REHEARSAL_CLEAN_LABEL_DONE",
                                                       "pr1567_dispatches": 1}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.clean_label_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["pr1567_dispatches"] == 1
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("clean_label_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.CLEAN_LABEL_TIMEOUT
    diff = rr.diff_sides("clean-label", {"facts": {"pr1567_dispatches": 0}},
                         {"facts": {"pr1567_dispatches": 1}})
    assert diff["changed"] == ["pr1567_dispatches"]


def test_clean_label_replay_sees_github_as_of_the_moment():
    """CHG-1201: later labels and runs are left out, a run finished later is
    still running, a recorded dispatch is a queued run, nothing is sent."""
    import clean_label_rehearsal as clr

    class Real:
        repository = "paulozterra/lf-programming-sandbox"

        def __init__(self):
            self.sent = []

        def request(self, method, path, data=None, *, raw=False):
            self.sent.append((method, path))
            if path.startswith("/actions/workflows/sandbox-train.yml/runs?"):
                return {"workflow_runs": [
                    {"id": 1, "event": "pull_request", "status": "completed", "conclusion": "success",
                     "created_at": "2026-12-21T20:00:00Z", "updated_at": "2026-12-21T20:40:00Z",
                     "run_started_at": "2026-12-21T20:00:05Z"},
                    {"id": 2, "event": "pull_request", "status": "completed", "conclusion": "success",
                     "created_at": "2026-12-21T20:50:00Z", "updated_at": "2026-12-21T20:51:00Z"}]}
            return {"number": 7, "state": "closed", "mergeable": None}

        def pages(self, path, field):
            return [{"event": "labeled", "created_at": "2026-12-21T20:00:00Z"},
                    {"event": "labeled", "created_at": "2026-12-21T20:50:00Z"}]

    real, queued = Real(), []
    replay = clr.Replay(real, 7, "2026-12-21T20:30:00Z", queued, {})
    assert replay.request("GET", "/pulls/7")["mergeable"] is True
    assert len(replay.pages("/issues/7/events", None)) == 1
    runs = replay.request("GET", "/actions/workflows/sandbox-train.yml/runs?event=pull_request&per_page=100")
    assert [(r["id"], r["status"], r["conclusion"]) for r in runs["workflow_runs"]] == [
        (1, "in_progress", None)]
    assert "created=%3C%3D2026-12-21T20:30:00Z" not in real.sent[-1][1]  # safe ":<=" kept literal
    replay.request("POST", clr.DISPATCH, {"ref": "main", "inputs": {"pr_number": "7"}})
    assert [m for m, _ in real.sent if m != "GET"] == []
    runs = replay.request("GET", "/actions/workflows/sandbox-train.yml/runs?event=workflow_dispatch&per_page=100")
    assert [r["status"] for r in runs["workflow_runs"]][-1] == "queued"


def test_reference_lot_runs_in_the_workers_environment_with_no_token(monkeypatch, tmp_path):
    """CHG-1202: req-1571's Home lot by reference through the original Worker
    and its visible commands; the examiner job (Worker environment), no token."""
    assert "reference-lot" in rr.KINDS and "reference-lot" in rr.PRECHECK_KINDS
    assert "reference-lot" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[5]).write_text(json.dumps({"status": "REHEARSAL_REFERENCE_LOT_DONE",
                                             "facts": {"status": "REHEARSAL_REFERENCE_LOT_DONE",
                                                       "worker_preflight": "PASS"}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.reference_lot_side(tmp_path, tmp_path)
    assert value["facts"]["worker_preflight"] == "PASS"
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("reference_lot_worker.py")
    assert seen["argv"][3] == seen["argv"][4] == str(tmp_path) and seen["argv"][6] == "--commands"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV)
    assert seen["timeout"] == rr.REFERENCE_LOT_TIMEOUT
    diff = rr.diff_sides("reference-lot", {"facts": {"worker_preflight": "TRACKED_SOURCE_UNIVERSE_MISMATCH"}},
                         {"facts": {"worker_preflight": "PASS"}})
    assert diff["changed"] == ["worker_preflight"]


def _reference_lot_worker():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "chg1210_reference_lot_worker", ROOT / "pilot/rehearsal/reference_lot_worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PAGE_BLANK_CONTEXT = ('"use client";\n\nimport { View } from "@/lib/view";\n\n'
                      'export default function Page() {\n  return <View />;\n}\n')
PAGE_CODE_CONTEXT = ('"use client";\nimport { View } from "@/lib/view";\n'
                     'export default function Page() {\n  return <View />;\n}\n')


@pytest.mark.parametrize("page", (PAGE_BLANK_CONTEXT, PAGE_CODE_CONTEXT))
def test_reference_lot_proposal_patch_applies(page, tmp_path):
    """CHG-1210: the synthetic proposal's patch is git diff's output untouched,
    so it applies whatever the page's context lines are. With the patch
    stripped (CHG-1203), a page whose hunk ends on an empty line (req-1571's
    Home page once its FRONTEND lot entered main) gave the Worker a corrupt
    patch and no visible command ran."""
    rlw = _reference_lot_worker()
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t.invalid",
           "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    target = tmp_path / "page.tsx"
    target.write_text(page, "utf-8")
    subprocess.run([*git, "add", "page.tsx"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "page"], check=True)
    target.write_text(rlw.synthetic_page(page, 90_000, "page.tsx"), "utf-8")
    patch = rlw.diff_patch(tmp_path)
    assert 85_000 <= len(patch.encode("utf-8")) <= 92_000
    stripped = patch.strip() + "\n"
    subprocess.run([*git, "checkout", "-q", "page.tsx"], check=True)
    check = subprocess.run([*git, "apply", "--check", "-"], input=patch, text=True,
                           capture_output=True)
    assert check.returncode == 0, check.stderr
    old = subprocess.run([*git, "apply", "--check", "-"], input=stripped, text=True,
                         capture_output=True)
    if page is PAGE_BLANK_CONTEXT:
        assert patch.endswith("\n \n") and old.returncode != 0 and "corrupt patch" in old.stderr
    else:   # the same bytes as before whenever the hunk does not end on an empty line
        assert stripped == patch and old.returncode == 0


RAN = ["frontend-install:PASS", "frontend-lint:PASS"]


def _lot_side(**facts):
    base = {"status": "REHEARSAL_REFERENCE_LOT_DONE", "worker_preflight": "PASS",
            "patch_bytes": 89_957, "patch_limit": 120_000, "commands": RAN}
    return {"facts": {**base, **facts}}


@pytest.mark.parametrize("enforce", (False, True))
def test_reference_lot_is_red_when_the_worker_runs_no_command(enforce, tmp_path, monkeypatch):
    """CHG-1210: dispatched by hand (no enforcement) too, a reference-lot side
    whose Worker ran no visible command while nothing stopped it (preflight
    PASS, patch within the limit) fails the run; the corrupt-patch run of
    24/12 (51604219469) was green with every command NOT_RUN."""
    case = dict(_flyway_case([]), kind="reference-lot", undo="")
    stalled = _lot_side(commands=[], proposal_reason="PATCH_REJECTED: corrupt patch")
    for label, sides in (("ref", {"base": _lot_side(), "ref": stalled}),
                         ("base,ref", {"base": stalled, "ref": stalled}),
                         ("ref", {"base": _lot_side(), "ref": {"facts": {"status": "REHEARSAL_REFERENCE_LOT_ERROR"}}}),
                         ("base", {"base": {"facts": {"status": "REHEARSAL_REFERENCE_LOT_NO_REPORT"}},
                                   "ref": _lot_side()})):
        folder = tmp_path / label.replace(",", "-") / str(len(list(tmp_path.iterdir())))
        assert _compare(folder, monkeypatch, case, sides, enforce=enforce) == 1
        [artifact] = (folder / "res").glob("*.json")
        assert json.loads(artifact.read_text())["verdict"] == "REHEARSAL_REFERENCE_LOT_NO_COMMANDS:" + label
    if not enforce:     # by hand, two sides that ran their commands stay a result
        assert _compare(tmp_path / "ok", monkeypatch, case,
                        {"base": _lot_side(), "ref": _lot_side()}, enforce=False) == 0


def test_reference_lot_keeps_a_refusal_of_the_rehearsed_code_as_a_result(tmp_path, monkeypatch):
    """CHG-1210: a failing preflight (CHG-1202's base side) or a proposal over
    the lot's limit (CHG-1203's base side) runs no command by design: still a
    result, red only under the self-test's expectations."""
    case = dict(_flyway_case([]), kind="reference-lot", undo="")
    for name, side in (("preflight", _lot_side(commands=[], worker_preflight="TRACKED_SOURCE_UNIVERSE_MISMATCH")),
                       ("limit", _lot_side(commands=[], patch_limit=60_000))):
        assert _compare(tmp_path / name, monkeypatch, case,
                        {"base": side, "ref": _lot_side()}, enforce=False) == 0
    assert rr.reference_lot_stalled({"base": None, "ref": _lot_side()}) == []


def test_reference_lot_self_test_cases_are_not_stalled():
    """The pinned reference-lot cases expect no command only where the rehearsed
    code refuses (preflight or limit): the new rule never contradicts them."""
    cases = json.loads((ROOT / "pilot/rehearsal/self_test_cases.json").read_text())["cases"]
    for case in (c for c in cases if c["kind"] == "reference-lot"):
        for label in ("base", "ref"):
            want = {e["fact"]: e["equals"] for e in case["expect"]
                    if e.get("side") == label and "equals" in e}
            if want.get("expected_green_failed") == []:
                continue        # the commands ran
            refused = (want.get("worker_preflight", "PASS") != "PASS"
                       or "max_patch_bytes" in str(want.get("proposal_reason", ""))
                       or want.get("patch_limit") == 60000)
            assert refused, (case["id"], label)


def test_wake_ready_runs_on_the_sides_with_only_the_read_token(monkeypatch, tmp_path):
    """CHG-1154: the programmer wake step on the real req1571frontend4, as of
    its CP3.6 runs; the generic side jobs, only the job's read token."""
    assert "wake-ready" in rr.KINDS
    assert "wake-ready" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS
                                + rr.PRECHECK_KINDS)
    assert rr.runs_side({"kind": "wake-ready"}, "base")
    assert "wake-ready" in _workflow()[True]["workflow_dispatch"]["inputs"]["kind"]["options"]
    seen = {}

    def fake_execute(argv, cwd, env, timeout=rr.TIMEOUT):
        seen.update(argv=argv, env=env, timeout=timeout)
        Path(argv[4]).write_text(json.dumps({"status": "REHEARSAL_WAKE_READY_DONE",
                                             "facts": {"status": "REHEARSAL_WAKE_READY_DONE",
                                                       "real_adds": 1}}))
        return {"rc": 0, "stdout_tail": "", "stderr_tail": "", "seconds": 0}

    monkeypatch.setattr(rr, "execute", fake_execute)
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.wake_ready_side(tmp_path, tmp_path, "job-read")
    assert value["facts"]["real_adds"] == 1
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("wake_ready_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
    assert seen["timeout"] == rr.WAKE_READY_TIMEOUT
    diff = rr.diff_sides("wake-ready", {"facts": {"real_adds": 0}}, {"facts": {"real_adds": 1}})
    assert diff["changed"] == ["real_adds"]


def test_wake_ready_replay_sees_github_as_of_the_moment():
    """CHG-1154: later events and runs are left out, a run finished later is
    still running, a recorded label write is an event at that moment, a failed
    removal changes nothing, and nothing is sent."""
    import wake_ready_rehearsal as wr

    class Real:
        def __init__(self):
            self.calls = 0

        def get(self, path):
            self.calls += 1
            if path.startswith(wr.RUNS):
                assert "created=%3C%3D2026-12-23T03:51:30Z" in path
                return {"workflow_runs": [
                    {"id": 1, "status": "completed", "conclusion": "failure",
                     "created_at": "2026-12-23T03:00:00Z", "updated_at": "2026-12-23T04:00:00Z"},
                    {"id": 2, "status": "completed", "conclusion": "failure",
                     "created_at": "2026-12-23T04:00:00Z", "updated_at": "2026-12-23T04:10:00Z"}]}
            raise AssertionError(path)

        def pages(self, path):
            assert path == "issues/1571/events"
            return [{"event": "labeled", "label": {"name": wr.LABEL}, "created_at": "2026-12-22T06:40:55Z"},
                    {"event": "unlabeled", "label": {"name": wr.LABEL}, "created_at": "2026-12-23T05:00:00Z"}]

    state = {"events": [], "writes": [], "fail_remove": 1}
    replay = wr.Replay(Real(), Path("."), "2026-12-23T03:51:30Z", state)
    assert replay.issue()["labels"] == [{"name": wr.LABEL}]       # the later unlabel is not seen
    runs = replay.runs_listing()["workflow_runs"]
    assert [(r["id"], r["status"], r["conclusion"]) for r in runs] == [(1, "in_progress", None)]
    with pytest.raises(RuntimeError):
        replay.remove_label(1571, wr.LABEL)
    assert replay.issue_labels(1571) == [wr.LABEL] and state["writes"] == ["03:51:30 remove-failed lf-lot-ready"]
    replay.remove_label(1571, wr.LABEL)
    replay.add_label(1571, wr.LABEL)
    assert wr.Replay(Real(), Path("."), "2026-12-23T03:54:00Z", state).events()[-1] == {
        "event": "labeled", "label": {"name": wr.LABEL}, "created_at": "2026-12-23T03:51:30Z"}
    assert "subprocess" in wr.GitHub.get.__code__.co_names                    # gh api GET only
    assert all(name not in wr.Replay.__dict__ for name in ("post", "patch", "delete"))


# ------------------------------------------------------------ t9-report (CHG-1114)

def test_t9_report_takes_up_to_four_requests(repo):
    case = _case(repo, kind="t9-report", request="req-1520  req-1571 req-1520")
    assert case["request"] == "req-1520 req-1571" and "t9-report" in rr.T9_KINDS
    assert "t9-report" not in rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS + rr.PRECHECK_KINDS
    for request, code in (("", "REHEARSAL_REQUEST_MISSING"), ("req-1 req-2 req-3 req-4 req-5", "REHEARSAL_REQUEST_INVALID"),
                          ("req-0", "REHEARSAL_REQUEST_INVALID"), ("req-1571; id", "REHEARSAL_REQUEST_INVALID"),
                          ("modifica SBX-X", "REHEARSAL_REQUEST_INVALID")):
        with pytest.raises(rr.Rejected) as raised:
            _case(repo, kind="t9-report", request=request)
        assert raised.value.code == code


def test_t9_report_diff_says_whether_main_and_ref_give_the_same_report():
    row = lambda j, m, s: {"status": "REPORT_BUILT", "json_digest": j, "markdown_digest": m,  # noqa: E731
                           "seconds": s, "api_calls": 10}
    base = {"requests": {"req-1520": row("a", "b", 90.0), "req-1571": row("c", "d", 100.0)}}
    ref = {"requests": {"req-1520": row("a", "b", 80.0), "req-1571": row("c", "x", 70.0)}}
    diff = rr.diff_sides("t9-report", base, ref)
    assert diff["reports_identical"] == {"req-1520": True, "req-1571": False}
    assert diff["all_identical"] is False and diff["seconds"]["req-1520"] == [90.0, 80.0]
    ref["requests"]["req-1571"]["markdown_digest"] = "d"
    assert rr.diff_sides("t9-report", base, ref)["all_identical"] is True
    assert rr.diff_sides("t9-report", {}, {})["all_identical"] is False
    rows = rr.check_diff([{"diff": "all_identical", "equals": True}, {"side": "ref", "fact": "x", "equals": 1}],
                         {"all_identical": True})
    assert rows == [{"diff": "all_identical", "equals": True, "actual": True, "ok": True}]


def test_t9_rehearsal_never_writes_and_strips_only_date_fields():
    sys.path.insert(0, str(ROOT / "pilot/rehearsal"))
    import t9_report_rehearsal as t9
    assert t9.strip_dates({"created_at": 1, "x": {"merged_at": 2, "ok": [{"date": 3, "n": 4}]}}) == {
        "x": {"ok": [{"n": 4}]}}

    class Real:
        def call(self, method, path, payload=None):
            assert method == "GET"
            return {"number": 1571, "state": "open"}

    dry = t9.DryAPI(Real())
    dry.call("POST", "/issues/1571/comments", {"body": "x"})
    dry.call("PATCH", "/issues/1571", {"state": "closed"})
    dry.call("DELETE", "/git/refs/heads/x")
    assert dry.call("GET", "/issues/1571")["state"] == "closed"
    assert [w["method"] for w in dry.writes] == ["POST", "PATCH", "DELETE"] and dry.reads == 1


# ------------------------------------------- CHG-1212: sweep-dry compares a sweep
def _sweep_side(**over):
    value = {"status": "REHEARSAL_SWEEP_DONE", "error": None,
             "outcomes": [{"status": "REQUEST_CLOSED"}, {"status": "BLOCKED"}]}
    value.update(over)
    return value


def test_sweep_side_sweeps_the_base_main_on_both_sides(monkeypatch, tmp_path):
    """CHG-1212: the ref side sweeps the base commit (main, with its main CI)
    with its own code; before, it swept its own commit as if it were main and
    stopped at WAITING_MAIN_CI after one call (run 51628421993)."""
    case = {"max_calls": 500, "base_sha": "a" * 40, "ref_sha": "b" * 40}
    seen = []
    monkeypatch.setattr(rr, "quota", lambda token: 5000)

    def fake(argv, cwd, env, timeout):
        seen.append(argv[4])
        Path(argv[5]).write_text(json.dumps(_sweep_side(gh_calls=3, api_calls_total=3)))
        return {"stdout_tail": "API_CALLS:TOTAL:3\n", "stderr_tail": ""}

    monkeypatch.setattr(rr, "execute", fake)
    for label in ("base", "ref"):
        out = tmp_path / label
        out.mkdir()
        value = rr.sweep_side(tmp_path, case, "t", label, out)
        assert value["facts"]["sweep_main"] == "a" * 40
        assert value["facts"]["sweep_finished"] is True
    assert seen == ["a" * 40, "a" * 40]


def test_sweep_finished_only_past_the_main_ci_gate():
    assert rr.sweep_finished(_sweep_side())
    assert rr.sweep_finished(_sweep_side(outcomes=[]))            # nothing left to do is a sweep
    for gate in rr.SWEEP_GATE_STATUSES:
        assert not rr.sweep_finished(_sweep_side(outcomes=[{"status": gate, "head_sha": "a" * 40}]))
    assert not rr.sweep_finished(_sweep_side(status="REHEARSAL_CALL_CAP_REACHED"))
    assert not rr.sweep_finished(_sweep_side(status="REHEARSAL_SWEEP_CRASHED", error="ChainBlocked: x"))
    assert not rr.sweep_finished(_sweep_side(error="x"))
    assert not rr.sweep_finished({"status": "REHEARSAL_SWEEP_NO_REPORT"})
    assert not rr.sweep_finished(_sweep_side(outcomes=None))


def _swept(finished=True, status="REHEARSAL_SWEEP_DONE"):
    return {"facts": {"status": status, "sweep_finished": finished, "writes_executed": 0}}


@pytest.mark.parametrize("enforce", (False, True))
def test_sweep_dry_is_red_when_a_side_does_not_finish(enforce, tmp_path, monkeypatch):
    """CHG-1212: dispatched by hand (no enforcement) too, a sweep-dry side that
    did not finish the sweep fails the run instead of a green RECORDED."""
    case = dict(_flyway_case([]), kind="sweep-dry", undo="")
    for label, sides in (("ref", {"base": _swept(), "ref": _swept(False)}),
                         ("base", {"base": _swept(False, "REHEARSAL_CALL_CAP_REACHED"), "ref": _swept()}),
                         ("ref", {"base": _swept(), "ref": _swept(False, "REHEARSAL_QUOTA_INSUFFICIENT")}),
                         ("base", {"base": _swept(None, "SKIPPED_NO_READER_APP"), "ref": _swept()}),
                         ("base,ref", {"base": _swept(False), "ref": _swept(False)})):
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        assert _compare(folder, monkeypatch, case, sides, enforce=enforce) == 1
        [artifact] = (folder / "res").glob("*.json")
        assert json.loads(artifact.read_text())["verdict"] == "REHEARSAL_SWEEP_NOT_FINISHED:" + label
    if not enforce:
        assert _compare(tmp_path / "ok", monkeypatch, case,
                        {"base": _swept(), "ref": _swept()}, enforce=False) == 0


def test_sweep_dry_self_test_may_skip_only_the_base_without_the_app(tmp_path, monkeypatch):
    """The PR self-test has no reader App: its base side skips by design; its
    ref side must still finish the sweep."""
    case = dict(_flyway_case([]), id="sweep-ref-branch", kind="sweep-dry", undo="")
    skip = _swept(None, "SKIPPED_NO_READER_APP")
    assert rr.sweep_unfinished(case, {"base": skip, "ref": _swept()}) == []
    assert rr.sweep_unfinished(case, {"base": skip, "ref": _swept(False)}) == ["ref"]
    assert rr.sweep_unfinished(dict(case, id="dispatch"), {"base": skip, "ref": _swept()}) == ["base"]


def test_sweep_dry_self_test_has_a_ref_that_is_not_main():
    cases = json.loads((ROOT / "pilot/rehearsal/self_test_cases.json").read_text())["cases"]
    sweeps = [c for c in cases if c["kind"] == "sweep-dry"]
    off_main = [c for c in sweeps if c["ref"] != "main"]
    assert off_main
    for case in sweeps:
        want = {e["fact"]: e.get("equals") for e in case["expect"] if e.get("side") == "ref"}
        assert want["sweep_finished"] is True
        assert want["sweep_main"] == case["base"]          # the same main as the base side


# --------------------------------------------------------------- CHG-1216
# A side that stops before comparing fails the rehearsal, dispatched by hand
# too, unless the case declares that stop as its expected result.

def _stop_side(status, **facts):
    return {"status": status, "facts": {"status": status, **facts}}


def _stop_case(kind, stops=(), case_id="dispatch"):
    case = dict(_flyway_case([]), id=case_id, kind=kind, undo="")
    case["expect_stop"] = list(stops)
    return case


def _stop_verdict(folder):
    [artifact] = (folder / "res").glob("*.json")
    return json.loads(artifact.read_text())["verdict"]


T9_OK = dict(reports={"req-1571": "REPORT_BUILT"}, prepare_status="PREPARED", close_status="CLOSE_DRY_DONE")
CHROMIUM_OK = dict(examiner_env_rc=0, examiner_browser_version="141.0", worker_browser_version="141.0",
                   frontend_canary="EXAM_READY_TO_PUBLISH")
# One row per group of CHG-1212's table: (group, kind, failing sides, a passing side).
GROUPS = [
    ("1 variant-path", "variant-path",
     [_stop_side("REHEARSAL_VARIANT_PATH_DONE", stopped_at="3_publicacion"),
      _stop_side("REHEARSAL_VARIANT_PATH_ERROR"), _stop_side("REHEARSAL_VARIANT_PATH_NO_REPORT"),
      _stop_side("REHEARSAL_VARIANT_PATH_TOKEN_MISSING")],
     _stop_side("REHEARSAL_VARIANT_PATH_DONE", stopped_at=None)),
    ("2 t9-report", "t9-report",
     [_stop_side("REHEARSAL_QUOTA_INSUFFICIENT"), _stop_side("REHEARSAL_T9_NO_REPORT"),
      _stop_side("REHEARSAL_T9_DONE", **dict(T9_OK, reports={"req-1571": "REPORT_FAILED"})),
      _stop_side("REHEARSAL_T9_DONE", **dict(T9_OK, reports={})),
      _stop_side("REHEARSAL_T9_DONE", **dict(T9_OK, prepare_status="PREPARE_FAILED:KeyError")),
      _stop_side("REHEARSAL_T9_DONE", **dict(T9_OK, close_status="CLOSE_DRY_FAILED:ValueError"))],
     _stop_side("REHEARSAL_T9_DONE", **dict(T9_OK, prepare_status="NOT_RUN_MAIN_CODE", close_status=None))),
    ("3 script kinds", "retire-trigger",
     [_stop_side("REHEARSAL_RETIRE_TRIGGER_ERROR"), _stop_side("REHEARSAL_RETIRE_TRIGGER_NO_REPORT"),
      _stop_side("REHEARSAL_RETIRE_TRIGGER_TOKEN_MISSING")],
     _stop_side("REHEARSAL_RETIRE_TRIGGER_DONE")),
    ("4 t7-dry", "t7-dry",
     [_stop_side("T7_BLOCKED", blocked=""), _stop_side("T7_BLOCKED", blocked="REUTILIZACION_INDETERMINADA"),
      _stop_side("REHEARSAL_SLUG_TAKEN"), _stop_side("T7_DONE")],
     _stop_side("LOTS_PLANNED", blocked="")),
    ("5 registry-diff", "registry-diff",
     [_stop_side("REHEARSAL_QUOTA_INSUFFICIENT"), _stop_side("REHEARSAL_REGISTRY_BLOCKED")],
     _stop_side("REHEARSAL_REGISTRY_DONE")),
    ("6 chromium-pin", "chromium-pin",
     [_stop_side("REHEARSAL_CHROMIUM_DONE", **dict(CHROMIUM_OK, examiner_env_rc=1)),
      _stop_side("REHEARSAL_CHROMIUM_DONE", **dict(CHROMIUM_OK, worker_browser_version=None)),
      _stop_side("REHEARSAL_CHROMIUM_DONE", **dict(CHROMIUM_OK, frontend_canary="REHEARSAL_CANARY_NOT_RUN")),
      _stop_side("REHEARSAL_CHROMIUM_DONE", **dict(CHROMIUM_OK, frontend_canary="EXAM_REFERENCE_FAILS_VISIBLE:x"))],
     _stop_side("REHEARSAL_CHROMIUM_DONE", **CHROMIUM_OK)),
    ("7 suites-diff", "suites-diff",
     [_stop_side("REHEARSAL_TESTS_ABSENT"), _stop_side("REHEARSAL_PYTEST_NO_REPORT")],
     _stop_side("REHEARSAL_SUITES_DONE", failed_count=2)),
    ("9 context-split", "context-split",
     [_stop_side("CONTEXT_SPLIT_FAILED"), _stop_side("REHEARSAL_CONTEXT_SPLIT_NO_REPORT")],
     _stop_side("CONTEXT_SPLIT_DONE")),
    ("10 reference-gate", "reference-gate",
     [_stop_side("REHEARSAL_REFERENCE_GATE_ERROR"), _stop_side("REHEARSAL_REFERENCE_GATE_NO_REPORT")],
     _stop_side("REHEARSAL_REFERENCE_GATE_DONE")),
    ("10 reuse-attested", "reuse-attested",
     [_stop_side("REHEARSAL_REUSE_ERROR"), _stop_side("REHEARSAL_REUSE_NO_REPORT")], _stop_side("REHEARSAL_REUSE_DONE")),
    ("10 context-budget", "context-budget",
     [_stop_side("REHEARSAL_CONTEXT_NO_REPORT")], _stop_side("REHEARSAL_CONTEXT_DONE")),
]


@pytest.mark.parametrize("group,kind,failing,passing", GROUPS, ids=[g[0] for g in GROUPS])
@pytest.mark.parametrize("enforce", (False, True))
def test_a_side_that_stops_before_comparing_is_red(group, kind, failing, passing, enforce, tmp_path, monkeypatch):
    for n, bad in enumerate(failing):
        for label, sides in (("base", {"base": bad, "ref": passing}), ("ref", {"base": passing, "ref": bad}),
                             ("base,ref", {"base": bad, "ref": bad})):
            folder = tmp_path / f"{n}-{label}"
            assert _compare(folder, monkeypatch, _stop_case(kind), sides, enforce=enforce) == 1, (bad, label)
            verdict = _stop_verdict(folder)
            assert verdict.startswith("REHEARSAL_SIDE_UNFINISHED:"), verdict
            assert [x.split("=")[0] for x in verdict.split(":", 1)[1].split(",")] == label.split(",")
    folder = tmp_path / "ok"
    assert _compare(folder, monkeypatch, _stop_case(kind), {"base": passing, "ref": passing}, enforce=False) == 0
    assert _stop_verdict(folder) == "RECORDED"


def test_data_flyway_runs_one_side_and_is_red_when_its_environment_breaks(tmp_path, monkeypatch):
    """Group 8: data-flyway still runs only the ref side; a broken environment,
    a missing U or migration, or a restart that left no report fail it; the
    restart's own FAIL is a result."""
    case = _stop_case("data-flyway")
    for bad in (_stop_side("REHEARSAL_FLYWAY_ENV_BROKEN", verdict="FAIL"), _stop_side("REHEARSAL_UNDO_ABSENT", verdict="FAIL"),
                _stop_side("REHEARSAL_MIGRATION_ABSENT", verdict="FAIL"),
                _stop_side("REHEARSAL_FLYWAY_DONE", verdict="FAIL", restart_status=None)):
        folder = tmp_path / bad["status"] / str(bad["facts"].get("restart_status", "x"))
        assert _compare(folder, monkeypatch, case, {"ref": bad}, enforce=False) == 1
        assert _stop_verdict(folder).startswith("REHEARSAL_SIDE_UNFINISHED:ref=")
    folder = tmp_path / "result"
    result = _stop_side("REHEARSAL_FLYWAY_DONE", verdict="FAIL", restart_status="DATA_FLYWAY_RESTART_FAIL")
    assert _compare(folder, monkeypatch, case, {"ref": result}, enforce=False) == 0
    assert _stop_verdict(folder) == "RECORDED"


def test_flyway_side_probes_the_database_before_any_migration(tmp_path, monkeypatch):
    undo = "apps/x/src/main/resources/db/rollback/U2__a.sql"
    (tmp_path / undo).parent.mkdir(parents=True)
    (tmp_path / undo).write_text("-- u\n")
    (tmp_path / "apps/x/src/main/resources/db/migration").mkdir(parents=True)
    (tmp_path / "apps/x/src/main/resources/db/migration/V2__a.sql").write_text("-- v\n")
    calls = []

    def execute(cmd, cwd, env, timeout=None, **kw):
        calls.append(cmd)
        return {"rc": 2, "stdout_tail": "", "stderr_tail": "could not connect", "seconds": 0}
    monkeypatch.setattr(rr, "execute", execute)
    value = rr.flyway_side(tmp_path, {"undo": undo, "undo_from_sha": ""})
    assert value["facts"] == {"status": "REHEARSAL_FLYWAY_ENV_BROKEN", "verdict": "FAIL"}
    assert len(calls) == 1 and calls[0][:2] == ["psql", "-X"] and rr.GUARD in calls[0]


def test_a_declared_stop_is_the_expected_result(tmp_path, monkeypatch):
    blocked = _stop_side("T7_BLOCKED", blocked="REUTILIZACION_INDETERMINADA")
    planned = _stop_side("LOTS_PLANNED", blocked="")
    stop = {"side": "base", "stop": "T7_BLOCKED:REUTILIZACION_INDETERMINADA"}
    # Declared for the side that stops: a result, not a failure.
    for enforce in (False, True):
        folder = tmp_path / f"declared-{enforce}"
        assert _compare(folder, monkeypatch, _stop_case("t7-dry", [stop]), {"base": blocked, "ref": planned},
                        enforce=enforce) == 0
        assert _stop_verdict(folder) == "EXPECTATIONS_MET"
    # Declared for the other side only: still red.
    folder = tmp_path / "other-side"
    assert _compare(folder, monkeypatch, _stop_case("t7-dry", [dict(stop, side="ref")]),
                    {"base": blocked, "ref": planned}, enforce=False) == 1
    # Declared but it did not happen: a result in a dispatch, red in the self-test.
    folder = tmp_path / "absent"
    assert _compare(folder, monkeypatch, _stop_case("t7-dry", [stop]), {"base": planned, "ref": planned},
                    enforce=False) == 0
    assert _stop_verdict(folder) == "EXPECTATIONS_NOT_MET"
    assert _compare(tmp_path / "absent-enforced", monkeypatch, _stop_case("t7-dry", [stop]),
                    {"base": planned, "ref": planned}, enforce=True) == 1
    # A T7 failure without a code is never a result, even "declared".
    crash = _stop_side("T7_BLOCKED", blocked="")
    folder = tmp_path / "crash"
    assert _compare(folder, monkeypatch, _stop_case("t7-dry", [dict(stop, stop="T7_BLOCKED:SIN_CODIGO")]),
                    {"base": crash, "ref": planned}, enforce=False) == 1
    # A stopped step and a canary's verdict are declarable too.
    for kind, side, sig in (
            ("variant-path", _stop_side("REHEARSAL_VARIANT_PATH_DONE", stopped_at="3_publicacion"), "STOPPED_AT:3_publicacion"),
            ("chromium-pin", _stop_side("REHEARSAL_CHROMIUM_DONE", **dict(CHROMIUM_OK, frontend_canary="EXAM_X:y")),
             "CHROMIUM_CANARY:EXAM_X:y")):
        folder = tmp_path / kind
        assert _compare(folder, monkeypatch, _stop_case(kind, [{"side": "base", "stop": sig}]),
                        {"base": side, "ref": _stop_side(side["status"], **{
                            **{k: v for k, v in side["facts"].items() if k != "status"},
                            "stopped_at": None, "frontend_canary": "EXAM_READY_TO_PUBLISH"})},
                        enforce=True) == 0


def test_expect_stop_is_validated_before_anything_runs():
    assert rr.parse_expect_stop("") == []
    assert rr.parse_expect_stop("both=T7_BLOCKED:REUTILIZACION_INDETERMINADA") == [
        {"side": "base", "stop": "T7_BLOCKED:REUTILIZACION_INDETERMINADA"},
        {"side": "ref", "stop": "T7_BLOCKED:REUTILIZACION_INDETERMINADA"}]
    assert rr.parse_expect_stop("base=STOPPED_AT:3_publicacion ref=STOPPED_AT:11_T40_fallido") == [
        {"side": "base", "stop": "STOPPED_AT:3_publicacion"}, {"side": "ref", "stop": "STOPPED_AT:11_T40_fallido"}]
    for bad in ("base=REHEARSAL_QUOTA_INSUFFICIENT", "ref=REHEARSAL_T9_NO_REPORT", "base=T7_BLOCKED",
                "other=STOPPED_AT:x", "base=STOPPED_AT:x base=STOPPED_AT:y", "both=STOPPED_AT:x ref=STOPPED_AT:y",
                "base=STOPPED_AT:a;rm", [{"side": "base"}], [{"side": "base", "stop": "X_ERROR"}], 7):
        with pytest.raises(rr.Rejected, match="REHEARSAL_EXPECT_STOP_INVALID"):
            rr.parse_expect_stop(bad)


def test_the_workflow_passes_expect_stop_to_the_plan():
    workflow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    inputs = workflow[True]["workflow_dispatch"]["inputs"]
    assert inputs["expect_stop"]["default"] == "" and inputs["expect_stop"]["required"] is False
    assert "INPUT_EXPECT_STOP: ${{ inputs.expect_stop }}" in WORKFLOW.read_text("utf-8")


def test_the_self_test_today_stays_green_with_its_declared_stops():
    """The rehearsals that compare well today give the same: every side of the
    last PR self-test (run 51637477331) passes the rule with the stops its cases
    declare, and removing a declaration turns exactly that case red."""
    facts = json.loads((ROOT / "pilot/rehearsal/fixtures/self_test_side_facts_chg1216.json").read_text())["cases"]
    cases = json.loads((ROOT / "pilot/rehearsal/self_test_cases.json").read_text())["cases"]
    assert sorted(facts) == sorted(c["id"] for c in cases)
    declared = []
    for case in cases:
        built = dict(case, expect_stop=rr.parse_expect_stop(case.get("expect_stop")))
        sides = {label: {"facts": value} for label, value in facts[case["id"]].items()}
        failing, rows = rr.unfinished_sides(built, sides)
        assert failing == [] and all(r["ok"] for r in rows), (case["id"], failing, rows)
        if built["expect_stop"]:
            declared.append(case["id"])
            assert rr.unfinished_sides(dict(built, expect_stop=[]), sides)[0], case["id"]
    assert sorted(declared) == ["rule-coverage-req1364", "t7-remark-login",
                                "variant-path-req1364", "variant-t40-retire-req1364"]


def test_every_kind_with_its_own_script_is_red_on_error_or_no_report():
    """Group 3, every kind: its real DONE status (from the self-test facts)
    passes; the same rehearsal ending in _ERROR or _NO_REPORT fails."""
    facts = json.loads((ROOT / "pilot/rehearsal/fixtures/self_test_side_facts_chg1216.json").read_text())["cases"]
    done = {}
    for sides in facts.values():
        for side in sides.values():
            if side["status"].startswith("REHEARSAL_") and side["status"].endswith("_DONE"):
                done.setdefault(side["kind"], side["status"])
    assert len(done) >= 24, sorted(done)
    for kind, status in sorted(done.items()):
        if kind in ("t9-report", "chromium-pin", "data-flyway", "sweep-dry"):
            continue                        # their DONE needs more facts; tested above
        assert rr.side_stop(kind, _stop_side(status)) is None, kind
        for bad in (status[:-5] + "_ERROR", status[:-5] + "_NO_REPORT"):
            assert rr.side_stop(kind, _stop_side(bad)) == (bad, False), (kind, bad)


# --- CHG-1326: verified-delivery ---------------------------------------------

def _delivery_step(control: bool) -> dict:
    text = ("set -euo pipefail\nargs=(--control control --source source --proposal proposal\n"
            '      --private "$RUNNER_TEMP/native-private" --task "$NATIVE_TASK"\n'
            '      --attempt "$NATIVE_ATTEMPT" --run-id "$NATIVE_RUN_ID")\n'
            'python3 control/pilot/worker_v08/native_run.py execute "${args[@]}"\n')
    if control:
        text += 'python3 control/pilot/worker_v08/verified_delivery.py --private "$RUNNER_TEMP/native-private"\n'
    return {"id": "worker", "shell": "bash", "run": text,
            "env": {"NATIVE_TASK": "", "NATIVE_ATTEMPT": "", "NATIVE_RUN_ID": "", "REMOTE": ""}}


DELIVERY_IDENTITY = {"NATIVE_TASK": "req1backend1", "NATIVE_ATTEMPT": "1", "NATIVE_RUN_ID": "7",
                     "NATIVE_PROPOSAL_SHA": "a" * 40}


def _delivery_replay(tmp_path, control: bool, body: bytes, exit_code: int = 0, step: dict | None = None) -> str:
    """The step on a made-up control/: its check only accepts the patch 'good'."""
    import verified_delivery_rehearsal as vr
    code = tmp_path / "work/control/pilot/worker_v08"
    code.mkdir(parents=True, exist_ok=True)
    (code / "native_run.py").write_text("raise SystemExit('the original Worker ran')\n")
    (code / "verified_delivery.py").write_text(
        "import os, pathlib, sys\n"
        "assert not [k for k in os.environ if 'TOKEN' in k]\n"
        "if (pathlib.Path(sys.argv[-1]) / 'public/worker.patch').read_bytes() != b'good':\n"
        "    print('BLOCKED:DELIVERY_PATCH_IS_NOT_THE_PROPOSAL', file=sys.stderr); sys.exit(1)\n")
    return vr.replay(step or _delivery_step(control), tmp_path / "work", tmp_path / "temp", DELIVERY_IDENTITY,
                     {"worker.patch": body}, exit_code)


def test_verified_delivery_replays_the_step_and_replaces_only_the_worker(tmp_path, monkeypatch):
    import verified_delivery_rehearsal as vr
    monkeypatch.setenv("GH_TOKEN", "x")
    assert _delivery_replay(tmp_path, True, b"good") == "DELIVERED"
    assert _delivery_replay(tmp_path, True, b"bad") == vr.PATCH_REFUSED
    assert _delivery_replay(tmp_path, True, b"good", 1) == "WORKER_FAILED"
    assert _delivery_replay(tmp_path, False, b"bad") == "DELIVERED"          # main before CHG-1323
    loose = _delivery_step(True)
    loose["run"] = loose["run"].replace("set -euo pipefail", "set +e")
    assert _delivery_replay(tmp_path, True, b"good", 1, loose) == "CONTROL_REACHED_AFTER_FAILURE"
    other = _delivery_step(True)
    other["run"] = other["run"].replace("--source source", "--source elsewhere")
    assert _delivery_replay(tmp_path, True, b"good", 0, other) == "WORKER_ARGUMENTS_UNEXPECTED"
    other = _delivery_step(True)
    other["env"]["NEW"] = "${{ secrets.X }}"
    with pytest.raises(vr.Unusable, match="WORKER_STEP_VARIABLE_UNKNOWN:NEW"):
        _delivery_replay(tmp_path, True, b"good", 0, other)


def test_verified_delivery_reads_the_step_of_this_tree_and_its_pinned_runs():
    import verified_delivery_rehearsal as vr
    step = vr.worker_step(ROOT)
    assert vr.step_environment(step, DELIVERY_IDENTITY)["NATIVE_TASK"] == "req1backend1"
    changes = [json.loads(p.read_text("utf-8")) for p in (ROOT / "standards/changes").glob("CHG-*.json")]
    for task, run, _attempt, _sha, integrated in vr.RUNS:
        found, = [c for c in changes if c["title"] == f"CP3.5: integración verificada nativa {task} (run {run})"]
        assert f"SHA-256 {integrated};" in found["reason"]
        assert (ROOT / f"pilot/worker_v08/native_tasks/{task}.json").is_file()


def test_verified_delivery_checks_the_run_and_its_artifacts():
    import io
    import zipfile
    import verified_delivery_rehearsal as vr

    def pack(names):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name in names:
                archive.writestr(name, name)
        return out.getvalue()

    class Fake:
        def __init__(self, **meta):
            self.meta = {"conclusion": "success", "display_title": "lf-native-auto-x-" + "a" * 40,
                         "path": ".github/workflows/worker-native.yml", **meta}
            self.expired, self.extra = False, ()

        def raw(self, path):
            if path == "actions/runs/7":
                return json.dumps(self.meta).encode()
            if path.startswith("actions/runs/7/artifacts"):
                return json.dumps({"artifacts": [{"id": i, "name": n, "expired": self.expired}
                                                 for i, n in enumerate(vr.ARTIFACTS)]}).encode()
            return pack(list(vr.ARTIFACTS.values())[int(path.split("/")[2])] + self.extra)

    gh = Fake()
    assert set(vr.real_files(gh, 7, "a" * 40)) == {"worker.patch", "attempt-proof.json", "status.json",
                                                    "feedback.json", "cost.json"}
    gh.extra = ("../x",)
    with pytest.raises(vr.Unusable, match="ARTIFACT_CONTENT_UNEXPECTED"):
        vr.real_files(gh, 7, "a" * 40)
    gh.expired = True
    assert vr.real_files(gh, 7, "a" * 40) is None
    for meta in ({"conclusion": "failure"}, {"path": ".github/workflows/ci.yml"}, {"display_title": "x"}):
        with pytest.raises(vr.Unusable, match="RUN_IDENTITY_MISMATCH"):
            vr.real_files(Fake(**meta), 7, "a" * 40)
    assert vr.changed(b"+++ b/x\n+one\n two\n") == b"+++ b/x\n+one \n two\n"


def test_verified_delivery_fails_the_rehearsal_when_it_proves_nothing(monkeypatch, tmp_path):
    def failing(case_id="dispatch", **ref):
        done = {"status": "REHEARSAL_VERIFIED_DELIVERY_DONE", "expired": []}
        sides = {"base": {"facts": {**done, "control": False, "not_ok": ["changed_patch"]}},
                 "ref": {"facts": {**done, "control": True, "not_ok": [], **ref}}}
        return rr.unfinished_sides({"id": case_id, "kind": "verified-delivery"}, sides)[0]
    assert failing() == []
    assert failing(not_ok=["req1571data1"]) == ["ref=DELIVERY_NOT_AS_EXPECTED"]
    assert failing(control=False) == ["ref=DELIVERY_CONTROL_ABSENT"]
    assert failing(expired=["req1571data1"]) == ["ref=DELIVERY_RUNS_EXPIRED"]
    assert failing("verified-delivery-chg1323", expired=["req1571data1"]) == []
    seen = {}
    monkeypatch.setattr(rr, "execute", lambda argv, cwd, env, timeout: seen.update(argv=argv, env=env) or {"rc": 1})
    monkeypatch.setenv("LF_GH_READ_TOKEN", "app")
    value = rr.verified_delivery_side(tmp_path, {"id": "dispatch"}, tmp_path, "job-read")
    assert value["facts"]["status"] == "REHEARSAL_VERIFIED_DELIVERY_NO_REPORT"
    assert seen["argv"][2].endswith("verified_delivery_rehearsal.py") and seen["env"]["GH_TOKEN"] == "job-read"
    assert not any(k in seen["env"] for k in rr.TOKEN_ENV if k != "GH_TOKEN")
