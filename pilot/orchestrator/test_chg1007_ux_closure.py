"""CHG-1007: visual fingerprints in the registry, the closure visual ledger,
its H_REPORT section, the UX review request and the split with the auditor."""
from __future__ import annotations

import copy
import json
import sys
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot import pinned_repo  # noqa: E402
from pilot.orchestrator import chain_lots, implemented_registry, pg37_evidence, pg37_publish  # noqa: E402
from pilot.ux import (derive_spec, ux_request, ux_review_request, visual_closure,  # noqa: E402
                      visual_ledger, visual_lot, visual_spec, visual_tests)

MAIN = "106fc53827037a749683dc8a2324a5a73aeaf203"
FIX = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
FICHA = "analysis/fixtures/sbx_saly_login"
SUITE = FICHA + "/visual_tests.json"
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
CFG = ux_request.config()
LOTS = {"lots": [{"id": "L1", "area": "BACKEND"}, {"id": "L2", "area": "FRONTEND"}]}
GATED = {"task_spec": {"acceptance_commands": [
    {"name": "frontend-install", "argv": ["npm", "ci"]},
    {"name": "frontend-visual-suite", "argv": ["lf-python", "pilot/worker_v08/playwright_gate.py",
                                               "--suite-file", SUITE, "--mutation-check"]}]}}
PLAIN = {"task_spec": {"acceptance_commands": [{"name": "frontend-install", "argv": ["npm", "ci"]}]}}


def _spec(contract):
    load = lambda name: json.loads((FIX / name).read_text("utf-8"))  # noqa: E731
    return derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=BLOCK, date="2026-12-16")


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "repo"
    ficha = root / FICHA
    ficha.mkdir(parents=True)
    (ficha / "SOURCE_PIN.json").write_text(json.dumps({"fixture_id": "SBX-SALY-LOGIN"}))
    doc = pinned_repo.read_json(FICHA + "/screen_contract.json", MAIN)
    doc["contract"]["visual"]["prototype"] = dict(BLOCK)
    (ficha / "screen_contract.json").write_text(json.dumps(doc))
    spec = _spec(doc["contract"])
    (ficha / "visual_spec.json").write_text(json.dumps(spec))
    (ficha / "visual_tests.json").write_text(visual_tests.suite_text(visual_tests.generate(spec)))
    run = root / "pilot/runs/req-9"
    (run / "templates").mkdir(parents=True)
    (run / "request.md").write_text("implementa SBX-SALY-LOGIN\n")
    (run / "request_meta.json").write_text(json.dumps({"date": "2026-12-18T10:00:00Z", "issue": 9}))
    (run / "templates/req9frontend2.task.json").write_text(json.dumps(PLAIN))
    return root


COMPLETED = {"L1": {"task_name": "req9backend1", "merge_sha": "1" * 40},
             "L2": {"task_name": "req9frontend2", "merge_sha": "2" * 40}}


# --- the registry ---------------------------------------------------------------------

def test_registry_records_visual_fingerprints_only_for_gated_lots(repo, monkeypatch):
    spec = json.loads((repo / FICHA / "visual_spec.json").read_text())
    assert visual_ledger.gated_suite(GATED["task_spec"]) == SUITE
    assert visual_ledger.gated_suite(PLAIN["task_spec"]) is None
    bad = copy.deepcopy(GATED)
    bad["task_spec"]["acceptance_commands"][1]["argv"][3] = "frontend/visible-tests/x.json"
    assert visual_ledger.gated_suite(bad["task_spec"]) is None
    expected = {r["requirement_code"]: r["content_sha256"] for r in visual_spec.requirements(spec)}
    assert visual_ledger.recorded_fingerprints(spec) == expected
    assert visual_ledger.recorded_fingerprints({"x": 1}) is None
    reads = []
    monkeypatch.setattr(implemented_registry, "json_at",
                        lambda root, sha, path: reads.append(path) or (spec if path.endswith("visual_spec.json")
                                                                       else None))
    front = {"area": "FRONTEND", "id": "L2"}
    assert implemented_registry._visual_fingerprints(repo, "2" * 40, GATED, front) == expected
    assert reads == [FICHA + "/visual_spec.json"]
    assert implemented_registry._visual_fingerprints(repo, "2" * 40, PLAIN, front) is None
    assert implemented_registry._visual_fingerprints(repo, "2" * 40, GATED, {"area": "BACKEND"}) is None
    assert implemented_registry._visual_fingerprints(
        repo, "2" * 40, GATED, {"area": "FRONTEND", "lot_kind": "CHARACTERIZATION"}) is None
    # and the visual ledger of the next request reads them back (CHG-1004)
    registry = {"entries": [{"area": "FRONTEND", "visual_fingerprints": expected}]}
    assert visual_ledger.registry_fingerprints(registry) == expected


def test_registry_on_main_has_no_visual_fingerprints_yet():
    registry = pinned_repo.read_json("pilot/registry/implemented.json", MAIN)
    assert not any("visual_fingerprints" in e for e in registry.get("entries", []))


# --- the closure visual ledger ------------------------------------------------------------

def test_closure_ledger_states(repo):
    shadow = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    assert shadow["state"] == visual_closure.SHADOW and shadow["fixture"] == "sbx_saly_login"
    assert shadow["review"] == {"state": "PENDIENTE", "issue_title": "UX_REVIEW: sbx_saly_login (req-9)"}
    assert shadow["requirements"] and all(r["state"] == visual_closure.SHADOW for r in shadow["requirements"])
    assert visual_closure.valid_snapshot(shadow)
    (repo / "pilot/runs/req-9/templates/req9frontend2.task.json").write_text(json.dumps(GATED))
    assert visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)["state"] == visual_closure.WITH_GATE
    no_lot = visual_closure.closing(repo, "req-9", {"lots": LOTS["lots"][:1]}, {"L1": COMPLETED["L1"]}, CFG)
    assert no_lot["state"] == visual_closure.NO_LOT and visual_closure.valid_snapshot(no_lot)
    (repo / FICHA / "visual_spec.json").unlink()
    no_spec = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    assert (no_spec["state"], no_spec["requirements"], no_spec["spec_sha256"]) == \
        (visual_closure.NO_SPEC, [], None)
    assert visual_closure.valid_snapshot(no_spec)
    for bad in ({**shadow, "extra": 1}, {**shadow, "state": "OTRO"},
                {**shadow, "review": {"state": "HECHA", "issue_title": shadow["review"]["issue_title"]}},
                {**shadow, "requirements": [{**shadow["requirements"][0], "state": visual_closure.NO_LOT}]}):
        assert not visual_closure.valid_snapshot(bad)


def test_closure_ledger_only_for_new_requests_with_a_prototype(repo):
    early = {**CFG, "closure_applies_to_requests_created_after": "2026-12-19T00:00:00Z"}
    assert visual_closure.closing(repo, "req-9", LOTS, COMPLETED, early) is None
    assert visual_closure.closing(repo, "req-9", LOTS, COMPLETED,
                                  {**CFG, "closure_applies_to_requests_created_after": None}) is None
    contract = json.loads((repo / FICHA / "screen_contract.json").read_text())
    contract["contract"]["visual"].pop("prototype")
    (repo / FICHA / "screen_contract.json").write_text(json.dumps(contract))
    assert visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG) is None


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """main once #1402 (cut 3) was integrated: request data plus the fichas (CHG-0972)."""
    return pinned_repo.checkout(tmp_path_factory.mktemp("main") / "repo", MAIN,
                                (*pinned_repo.REQUEST_PATHS, "analysis/fixtures"))


def test_no_request_on_main_gets_a_visual_ledger(pinned):
    from pilot.config.project_config import storage_path
    folders = sorted(storage_path("requests_root", root=pinned).glob("req-*"))
    assert len(folders) >= 18
    for folder in folders:
        assert pg37_publish.closure_visual(folder) is None, folder.name
        lots_file = folder / "lots.json"
        if not lots_file.is_file():
            continue
        assert visual_closure.closing(pinned, folder.name, json.loads(lots_file.read_text("utf-8")), {}) is None


def test_state_and_h_report(repo):
    ledger = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    state = {"stage": "LOTS_PLANNED"}
    lots = {"lots": [{"id": "L1"}, {"id": "L2"}]}
    before = chain_lots.complete_candidate_state(state, COMPLETED, lots)
    assert "visual_ledger" not in before
    after = chain_lots.complete_candidate_state(state, COMPLETED, lots, None, ledger)
    assert after == {**before, "visual_ledger": ledger}
    # the H_REPORT is byte for byte the same without a visual ledger
    assert pg37_evidence.render("req-9", []) == pg37_evidence.render("req-9", [], None, None)
    text = pg37_evidence.render("req-9", [], None, ledger)
    assert "## Revisión UX" in text and "UX_REVIEW: sbx_saly_login (req-9)" in text
    assert text.index("## Revisión UX") < text.index("## Límites")
    assert all(r["requirement_code"] in text for r in ledger["requirements"])
    folder = repo / "pilot/runs/req-9"
    (folder / "state.json").write_text(json.dumps(after))
    assert pg37_publish.closure_visual(folder) == ledger
    (folder / "state.json").write_text(json.dumps({**after, "visual_ledger": {"schema_version": "X"}}))
    with pytest.raises(ValueError, match="CP37_VISUAL_LEDGER_INVALID"):
        pg37_publish.closure_visual(folder)


# --- the UX review request ------------------------------------------------------------------

class FakeGitHub:
    def __init__(self, issues=()):
        self.issues = list(issues)
        self.posts = []

    def __call__(self, args, payload=None):
        if args[:2] == ["-X", "POST"]:
            self.posts.append((args[2], payload))
            if args[2].endswith("/issues"):
                self.issues.append({"title": payload["title"], "user": {"login": "github-actions[bot]"},
                                    "number": 100 + len(self.issues)})
                return {"number": 100 + len(self.issues)}
            return {}
        return [self.issues]


def test_review_request_opens_once(repo):
    assert ux_review_request.open_reviews(repo, "o/r", FakeGitHub()) == ["UX_REVIEW_NONE"]
    ledger = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    state = chain_lots.complete_candidate_state({"stage": "LOTS_PLANNED"}, COMPLETED,
                                                {"lots": [{"id": "L1"}, {"id": "L2"}]}, None, ledger)
    (repo / "pilot/runs/req-9/state.json").write_text(json.dumps(state))
    gh = FakeGitHub()
    assert ux_review_request.open_reviews(repo, "o/r", gh, dry_run=True) == ["req-9:UX_REVIEW_WOULD_OPEN"]
    assert gh.posts == []
    assert ux_review_request.open_reviews(repo, "o/r", gh) == ["req-9:UX_REVIEW_OPENED"]
    (path, payload), = gh.posts
    assert path == "repos/o/r/issues" and payload["labels"] == ["ux-review"]
    assert payload["title"] == "UX_REVIEW: sbx_saly_login (req-9)"
    assert "solo el informe de diferencias" in payload["body"] and "prototype" not in payload["body"].lower()
    assert ux_review_request.open_reviews(repo, "o/r", gh) == ["req-9:UX_REVIEW_ALREADY_OPENED"]
    assert len(gh.posts) == 1


def test_main_opens_no_review(pinned):
    assert ux_review_request.pending(pinned) == []


# --- the split with the auditor -------------------------------------------------------------

def test_auditor_does_not_see_visual_requirements(repo):
    from pilot.audit import build_input
    ledger = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    folder = repo / "pilot/runs/req-9"
    (folder / "state.json").write_text(json.dumps({"stage": "CHAIN_COMPLETE_CANDIDATE", "visual_ledger": ledger}))
    assert build_input.audit_focus(folder) == []
    # the auditor's criteria come from the A9 rules (the login of Saly on main): never a visual requirement
    analysis = pinned_repo.read_json("pilot/runs/req-1364/analysis.json", MAIN)
    criteria = build_input.rule_criteria(analysis)
    assert criteria and all(c.startswith("RULE:") and "-VR-" not in c for c in criteria)


def test_chg1012_review_scope_is_the_push_or_the_forced_request(repo, tmp_path):
    ledger = visual_closure.closing(repo, "req-9", LOTS, COMPLETED, CFG)
    state = chain_lots.complete_candidate_state({"stage": "LOTS_PLANNED"}, COMPLETED,
                                                {"lots": [{"id": "L1"}, {"id": "L2"}]}, None, ledger)
    calls = []

    def gh(args, payload=None):
        calls.append(args)
        return FakeGitHub()(args, payload)
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True,  # noqa: E731
                                    capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "--allow-empty", "-m", "a")
    before = git("rev-parse", "HEAD")
    (repo / "pilot/runs/req-9/state.json").write_text(json.dumps(state))
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "close req-9")
    after = git("rev-parse", "HEAD")
    (repo / "pilot/runs/req-9/H_REPORT.md").write_text("x\n")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "report only")
    report = git("rev-parse", "HEAD")
    event = tmp_path / "event.json"

    def push(a, b):
        event.write_text(json.dumps({"before": a, "after": b}))
        return ux_review_request.scope(repo, {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_PATH": str(event)})
    assert push(before, after) == {"req-9"}
    assert push(after, report) == set()
    assert push("0" * 40, after) is None              # first push of a branch: look at all
    assert ux_review_request.scope(repo, {"GITHUB_EVENT_NAME": "workflow_dispatch", "REQUEST": "req-9"}) == {"req-9"}
    assert ux_review_request.scope(repo, {"GITHUB_EVENT_NAME": "workflow_dispatch", "REQUEST": ""}) is None
    # Out of scope: no API call at all; in scope: the same decision as before.
    assert ux_review_request.open_reviews(repo, "o/r", gh, only=set()) == ["UX_REVIEW_NONE"]
    assert calls == []
    assert ux_review_request.open_reviews(repo, "o/r", gh, dry_run=True,
                                          only={"req-9"}) == ["req-9:UX_REVIEW_WOULD_OPEN"]
