"""CHG-0979 (owner, 15/12/2026, point 3 of CHG-0977's brief): T26 re-derives the
pages of a FRONTEND lot that is already registered, only when its task never ran.

req-1364's FRONTEND lot (``req1364frontend2``) was registered (#1375) before
CHG-0977 with ``frontend/src/app/sbx-saly-login/page.tsx``. Re-derived from the
ficha routes on main it publishes ``/saly-login``, the provisional
``/saly-inicio`` and ``/saly-recuperar``. Real requests are read at a fixed
commit (CHG-0972), never from the live tree; synthetic tasks for the gates.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import pinned_repo
from pilot.orchestrator import chain_lots, pending_plan_refresh as ppr, t4_admission
from pilot.orchestrator.intake import canonical

REQUESTS, REGISTRATIONS, PLANS = pinned_repo.storage_roots()
# main once CHG-0977 was integrated (#1376); req1364frontend2 registered, never run
MAIN_0B90B91 = "0b90b91c8c56853c59a8bfd10807deb130f462c6"
SALY_PAGES = ["frontend/src/app/saly-inicio/page.tsx", "frontend/src/app/saly-login/page.tsx",
              "frontend/src/app/saly-recuperar/page.tsx", "frontend/src/lib/sbx-saly-login.ts"]
SALY_BEFORE = ["frontend/src/app/saly-recuperar/page.tsx", "frontend/src/app/sbx-saly-login/page.tsx",
               "frontend/src/lib/sbx-saly-login.ts"]


@pytest.fixture(scope="module")
def main_tree(tmp_path_factory) -> Path:
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", MAIN_0B90B91, paths=None)


def _completed(root: Path, request: str) -> dict:
    """The integrated BACKEND lot of req-1364 (#1370) as CP3.6 passes it."""
    lots = json.loads((root / REQUESTS / request / "lots.json").read_text("utf-8"))
    backend = next(lot for lot in lots["lots"] if lot["area"] == "BACKEND")
    return {backend["id"]: {"task_name": "req1364backend1",
                            "expected_files": list(backend["write_paths"])}}


# ---------------------------------------------------------------- req-1364 real

def test_req1364_registered_frontend_lot_derives_the_ficha_pages(main_tree):
    current, derived = ppr.registered_pages(main_tree, "req-1364", "SOL-001")
    assert current == SALY_BEFORE
    assert derived == SALY_PAGES


def test_req1364_refresh_keeps_the_task_and_gives_a_variant_with_four_pages(tmp_path):
    root = pinned_repo.checkout(tmp_path / "main", MAIN_0B90B91, paths=None)
    folder = root / REQUESTS / "req-1364"
    template = f"{REQUESTS}/req-1364/templates/req1364frontend2.task.json"
    before = json.loads((root / template).read_text("utf-8"))["task_spec"]
    backend_before = [l for l in json.loads((folder / "lots.json").read_text())["lots"]
                      if l["area"] == "BACKEND"]
    changed = ppr.refresh_registered_pages(root, "req-1364", _completed(root, "req-1364"), "SOL-001")
    assert {f"{REQUESTS}/req-1364/lots.json", f"{REQUESTS}/req-1364/state.json",
            template} <= set(changed)
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    frontend = next(l for l in lots["lots"] if l["area"] == "FRONTEND")
    assert frontend["write_paths"] == SALY_PAGES
    assert [l for l in lots["lots"] if l["area"] == "BACKEND"] == backend_before
    state = json.loads((folder / "state.json").read_text("utf-8"))
    assert state["lots_sha256"] == hashlib.sha256(canonical(lots)).hexdigest()
    after = json.loads((root / template).read_text("utf-8"))["task_spec"]
    assert after["task_id"] == before["task_id"]
    assert after["write_path_patterns"] == SALY_PAGES and after["max_changed_files"] == 4
    assert sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k)) == [
        "max_changed_files", "write_path_patterns"]
    # Once main carries the refreshed template, CP3.6 registers a variant.
    def diff(_base):
        return set()
    assert t4_admission.registration_variant(root, "req1364frontend2", template, diff) \
        == "req1364frontend22"
    # Idempotent: the pages are now the ficha's.
    assert ppr.refresh_registered_pages(root, "req-1364", _completed(root, "req-1364"), "SOL-001") == []


@pytest.mark.parametrize("request_id,lot_id", [
    ("req-1226", "SOL-001"), ("req-1095", "SOL-001"), ("req-1005", "SOL-001"), ("req-973", "SOL-001")])
def test_earlier_frontend_lots_keep_their_pages(main_tree, request_id, lot_id):
    """B2B login (req-1005, req-973, req-1226 frontend5) and the collaborator
    list (req-1095 frontend4): re-derived on main, their pages do not change."""
    current, derived = ppr.registered_pages(main_tree, request_id, lot_id)
    assert current == derived


def test_the_module_comes_from_the_lib_file_when_no_contract_is_reused(main_tree):
    """req-1338 (BLOCKED, so never swept) has no contract_module: T1's lib file
    names the module, and the pages are the ficha's as for req-1364."""
    current, derived = ppr.registered_pages(main_tree, "req-1338", "SOL-001")
    assert current == SALY_BEFORE and derived == SALY_PAGES
    # A FRONTEND lot without a module of its own (a visible-test lot) keeps its paths.
    assert ppr.registered_pages(main_tree, "req-1226", "SOL-Kd368f2f0c27f") is None


def test_a_completed_or_non_frontend_lot_is_never_refreshed(main_tree):
    completed = _completed(main_tree, "req-1364")
    with pytest.raises(ppr.PlanRefreshBlocked, match="COMPLETED_LOT_CHANGED"):
        ppr.refresh_registered_pages(main_tree, "req-1364", completed, "SOL-002")
    assert ppr.registered_pages(main_tree, "req-1364", "SOL-002") is None


def test_a_plan_without_its_analysis_keeps_its_pages(tmp_path):
    folder = tmp_path / REQUESTS / "req-1"
    folder.mkdir(parents=True)
    (folder / "lots.json").write_text(json.dumps({"lots": [{"id": "L1", "area": "FRONTEND"}]}))
    assert ppr.registered_pages(tmp_path, "req-1", "L1") is None


# ---------------------------------------------------------------- the three conditions

TASK = "req1frontend2"
SHA = "a" * 40


def _activity(worker=(), precheck=(), trigger=(), proposal=False, broken=False):
    listings = {"worker-native.yml": list(worker), "worker-native-precheck.yml": list(precheck),
                "worker-native-precheck-trigger.yml": list(trigger)}

    def api(path):
        name = path.split("/")[2]
        if broken and name == "worker-native.yml":
            return {"total_count": 5, "workflow_runs": []}
        rows = listings[name]
        return {"total_count": len(rows), "workflow_runs": rows}

    def run(*args, **_):
        assert args[:3] == ("git", "ls-remote", "--heads")
        return f"{SHA}\trefs/heads/{args[-1]}" if proposal else ""

    with patch.object(chain_lots, "api", side_effect=api), \
         patch.object(chain_lots, "run", side_effect=run):
        return chain_lots.task_activity(TASK)


def _run(title, status="completed", conclusion="failure", **extra):
    return {"display_title": title, "status": status, "conclusion": conclusion,
            "head_branch": "main", "run_attempt": 1, **extra}


def test_a_task_that_never_ran_is_free():
    assert _activity(worker=[_run(f"lf-native-{TASK}2-a1-{SHA}"),
                             _run(f"lf-native-req1frontend3-a1-{SHA}")]) is None


@pytest.mark.parametrize("title", [f"lf-native-{TASK}-a1-{SHA}", f"lf-native-req-1-{TASK}-a2-{SHA}",
                                   f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}",
                                   f"lf-native-infra-retry-{TASK}-{SHA}"])
def test_a_charged_or_finished_attempt_leaves_the_lot_untouched(title):
    assert _activity(worker=[_run(title)]) == "WORKER_RUN_EXISTS"
    assert _activity(worker=[_run(title, conclusion="cancelled")]) == "WORKER_RUN_EXISTS"


def test_a_run_in_progress_leaves_the_lot_untouched():
    assert _activity(worker=[_run(f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}",
                                  status="in_progress", conclusion=None)]) == "WORKER_RUN_IN_PROGRESS"
    assert _activity(precheck=[_run(f"lf-native-precheck-lf/native-precheck/{TASK}-{SHA}",
                                    status="queued", conclusion=None)]) == "PRECHECK_IN_PROGRESS"
    assert _activity(trigger=[_run("lf-native-precheck-trigger", status="in_progress",
                                   conclusion=None, head_branch=f"lf/native-precheck/{TASK}")]) \
        == "PRECHECK_IN_PROGRESS"
    # A finished precheck is never an attempt.
    assert _activity(precheck=[_run(f"lf-native-precheck-lf/native-precheck/{TASK}-{SHA}")]) is None


def test_a_proposal_branch_or_an_unreadable_history_leaves_the_lot_untouched():
    assert _activity(proposal=True) == "PROPOSAL_BRANCH_EXISTS"
    assert _activity(broken=True) == "WORKER_RUN_HISTORY_UNREADABLE"


# ---------------------------------------------------------------- the sweep

LOT = "L1"
LOTS = {"lots": [{"id": LOT, "area": "FRONTEND", "depends_on": []}]}
BINDINGS = {LOT: {"task_name": TASK, "lot_id": LOT,
                  "template_path": f"{REQUESTS}/req-1/templates/{TASK}.task.json",
                  "holdout_metadata_path": f"{REQUESTS}/req-1/claude_meta/{TASK}.json"}}


def _sweep(root: Path, *, refreshed=None, pending_integration=(), area="FRONTEND"):
    registrations = root / "registrations"
    registrations.mkdir(exist_ok=True)
    (registrations / (TASK + ".json")).write_text("{}", "utf-8")
    calls, variants = [], []

    def refresh(request, lot_id, binding, completed, head):
        calls.append((request, lot_id, binding["task_name"]))
        return refreshed

    def variant_of(_root, task, _template, _diff):
        variants.append(task)
        return None

    lots = {"lots": [dict(LOTS["lots"][0], area=area)]}
    with patch.object(chain_lots, "ROOT", root), \
         patch.object(chain_lots, "request_state", return_value="OPEN"), \
         patch.object(chain_lots, "completed_lots", return_value={}), \
         patch.object(chain_lots, "lot_recoveries", return_value={}), \
         patch.object(chain_lots, "s2_lot_verdicts", return_value=[]), \
         patch.object(chain_lots, "complete_registered_exam_requests", return_value=[]), \
         patch.object(chain_lots, "request_all_lot_exams", return_value=[]), \
         patch.object(chain_lots, "failed_lots", return_value={}), \
         patch.object(chain_lots, "progress", return_value={"stage": "LOTS_PLANNED",
                                                            "ready_lot_ids": [LOT]}), \
         patch.object(chain_lots, "storage_path",
                      side_effect=lambda _kind, *parts, root=None: registrations.joinpath(*parts)), \
         patch.object(chain_lots, "open_integration_branches", return_value=[]), \
         patch.object(chain_lots, "pending_lot_integrations",
                      return_value=list(pending_integration)), \
         patch.object(chain_lots, "registration_variant", side_effect=variant_of), \
         patch.object(chain_lots, "owner_withdrawal_step", return_value=None), \
         patch.object(chain_lots, "publish_registered_page_refresh", side_effect=refresh):
        outcomes = chain_lots.process_one_plan(
            "req-1", lots, {"stage": "LOTS_PLANNED"}, BINDINGS, "c" * 40, "TRAIN", True,
            None, None, [])
    return outcomes, calls, variants


def test_the_sweep_publishes_the_page_refresh_and_waits(tmp_path):
    draft = {"status": "PAGE_REFRESH_DRAFT", "task": TASK, "draft_pr": "url"}
    outcomes, calls, _ = _sweep(tmp_path, refreshed=draft)
    assert calls == [("req-1", LOT, TASK)]
    assert outcomes == [{"request": "req-1", "lot_id": LOT, **draft}]


def test_an_open_integration_is_never_refreshed(tmp_path):
    outcomes, calls, variants = _sweep(tmp_path, pending_integration=[f"lf/native-integration/{TASK}-run-1"])
    assert calls == [] and variants == []
    assert outcomes[0]["status"] == "LOT_PASS_PENDING_INTEGRATION"


def test_a_lot_with_its_pages_or_a_skipped_refresh_keeps_its_flow(tmp_path):
    outcomes, calls, variants = _sweep(tmp_path, refreshed=None)
    assert (outcomes, calls, variants) == ([], [("req-1", LOT, TASK)], [TASK])
    skipped = {"status": "PAGE_REFRESH_SKIPPED", "task": TASK, "reason_code": "WORKER_RUN_EXISTS"}
    outcomes, _, variants = _sweep(tmp_path, refreshed=skipped)
    assert outcomes == [{"request": "req-1", "lot_id": LOT, **skipped}] and variants == [TASK]


def test_a_backend_lot_is_never_refreshed(tmp_path):
    _, calls, variants = _sweep(tmp_path, area="BACKEND")
    assert calls == [] and variants == [TASK]


def test_publish_checks_the_task_before_any_draft(tmp_path):
    pages = (SALY_BEFORE, SALY_PAGES)
    with patch.object(ppr, "registered_pages", return_value=pages), \
         patch.object(chain_lots, "task_activity", return_value="WORKER_RUN_EXISTS"), \
         patch.object(chain_lots, "worktree") as worktree, \
         patch.object(chain_lots, "close_stale_drafts") as close:
        result = chain_lots.publish_registered_page_refresh("req-1", LOT, BINDINGS[LOT], {}, "c" * 40)
    assert result["status"] == "PAGE_REFRESH_SKIPPED" and result["reason_code"] == "WORKER_RUN_EXISTS"
    worktree.assert_not_called(); close.assert_not_called()
    with patch.object(ppr, "registered_pages", return_value=(SALY_PAGES, SALY_PAGES)), \
         patch.object(chain_lots, "task_activity") as activity:
        assert chain_lots.publish_registered_page_refresh("req-1", LOT, BINDINGS[LOT], {}, "c" * 40) is None
    activity.assert_not_called()


def test_an_open_page_refresh_draft_is_kept_while_main_moves(tmp_path):
    """The owner labels it: it is never closed and reopened under a new CHG."""
    pages = (SALY_BEFORE, SALY_PAGES)
    with patch.object(ppr, "registered_pages", return_value=pages), \
         patch.object(chain_lots, "task_activity", return_value=None), \
         patch.object(chain_lots, "pending_draft", return_value=True) as pending, \
         patch.object(chain_lots, "close_stale_drafts") as close, \
         patch.object(chain_lots, "worktree") as worktree:
        result = chain_lots.publish_registered_page_refresh("req-1", LOT, BINDINGS[LOT], {}, "d" * 40)
    assert result["status"] == "PLAN_REFRESH_PENDING"
    pending.assert_called_once_with(f"lf/native-registration/plan-{TASK}-")
    close.assert_not_called(); worktree.assert_not_called()


# ---------------------------------------------------------------- Policy C

def test_policy_c_never_labels_the_plan_pr_of_a_registered_task(tmp_path):
    from pilot import auto_integrate as ai
    registrations = tmp_path / "registrations"
    registrations.mkdir()
    plan = f"lf/native-registration/plan-{TASK}-0123456789ab"
    with patch.object(ai, "storage_path",
                      side_effect=lambda _kind, *parts, **_: registrations.joinpath(*parts)):
        ai.registered_plan_needs_owner(plan)                 # task not registered: Policy C as before
        (registrations / (TASK + ".json")).write_text("{}")
        with pytest.raises(ai.PolicyBlocked, match="REGISTERED_PLAN_REQUIRES_OWNER"):
            ai.registered_plan_needs_owner(plan)
        # Other registration-family PRs of the same task keep Policy C.
        ai.registered_plan_needs_owner(f"lf/native-registration/{TASK}-0123456789ab")
        ai.registered_plan_needs_owner(f"lf/native-registration/pack-{TASK}-0123456789ab")


def test_the_owner_label_on_that_plan_pr_still_reaches_the_train():
    from pilot import auto_integrate as ai
    from pilot.orchestrator import request_lifecycle
    pr = {"head": {"ref": f"lf/native-registration/plan-{TASK}-0123456789ab", "sha": "e" * 40},
          "labels": [{"name": ai.READY_LABEL}]}

    class Api:
        def request(self, method, path, body=None):
            assert method == "GET"
            return pr

    with patch.object(ai, "pr_files", return_value=["x"]), \
         patch.object(ai, "eligible_pr", return_value="registration"), \
         patch.object(request_lifecycle, "require_pr_open", return_value=None), \
         patch.object(ai, "registered_plan_needs_owner",
                      side_effect=ai.PolicyBlocked("REGISTERED_PLAN_REQUIRES_OWNER")), \
         patch.object(ai, "labeled_bot_pr", return_value="OWNER_LABEL_SEEN") as labeled:
        assert ai.evaluate_one(Api(), 7) == "OWNER_LABEL_SEEN"
    labeled.assert_called_once()


def test_without_the_owner_label_policy_c_stops_before_any_check_or_label(tmp_path):
    from pilot import auto_integrate as ai
    from pilot.orchestrator import request_lifecycle
    registrations = tmp_path / "registrations"
    registrations.mkdir()
    (registrations / (TASK + ".json")).write_text("{}")
    pr = {"head": {"ref": f"lf/native-registration/plan-{TASK}-0123456789ab", "sha": "e" * 40},
          "labels": []}
    calls = []

    class Api:
        def request(self, method, path, body=None):
            calls.append((method, path))
            return pr

        def pages(self, *args):
            calls.append(("PAGES",) + args)
            return []

    with patch.object(ai, "pr_files", return_value=["x"]), \
         patch.object(ai, "eligible_pr", return_value="registration"), \
         patch.object(request_lifecycle, "require_pr_open", return_value=None), \
         patch.object(ai, "storage_path",
                      side_effect=lambda _kind, *parts, **_: registrations.joinpath(*parts)):
        with pytest.raises(ai.PolicyBlocked, match="REGISTERED_PLAN_REQUIRES_OWNER"):
            ai.evaluate_one(Api(), 7)
    assert calls == [("GET", "/pulls/7")]
