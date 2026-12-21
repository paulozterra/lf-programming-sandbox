"""CHG-1008 (owner-approved 16/12/2026): Policy C accepts the UX routine's PR
(lf/ux/<fixture>) like exam PRs: ux_request.verify_issue binds it to one open
bot ux-request issue, ux_policy.identity fixes its paths and ux_policy.classify
(trusted main tooling, the PR's blobs at its exact head) decides AUTO or
OWNER_REQUIRED (a new image or font, rule 3). Offline: no network, no token.
The ficha is read pinned to a main commit (CHG-0972); the spec comes from the
SYNTHETIC rehearsal measurements, never a real prototype."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "pilot")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import auto_integrate as ai  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.policy_c_handoff import should_notify  # noqa: E402
from pilot.ux import derive_spec, ux_policy, ux_request, visual_tests  # noqa: E402

MAIN = "b517648300625755d6a74a5014854651d11132f6"   # main once #1403 (CHG-1000) was integrated
FIXTURE = "sbx_saly_login"
FOLDER = f"analysis/fixtures/{FIXTURE}"
SPEC, SUITE, PIN = (f"{FOLDER}/visual_spec.json", f"{FOLDER}/visual_tests.json", f"{FOLDER}/SOURCE_PIN.json")
HEAD = "c" * 40
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
SYNTH = ROOT / "pilot/ux/fixtures/synthetic_saly_login"


@pytest.fixture(scope="module")
def ficha():
    document = pinned_repo.read_json(f"{FOLDER}/screen_contract.json", MAIN)
    document["contract"]["visual"]["prototype"] = dict(BLOCK)
    return document, pinned_repo.read_json(PIN, MAIN)


def _spec(contract, *, auto: bool) -> bytes:
    load = lambda name: json.loads((SYNTH / name).read_text("utf-8"))  # noqa: E731
    spec = derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=contract, fixture=FIXTURE, prototype=BLOCK, date="2026-12-16")
    if auto:   # only the approved wide logo: no new image or font
        spec["assets"] = spec["assets"][:1]
        for layout in spec["composition"]:
            for region in layout["regions"]:
                region.pop("background", None)
    return json.dumps(spec).encode("utf-8")


def _suite(raw: bytes) -> bytes:
    return visual_tests.suite_text(visual_tests.generate(json.loads(raw))).encode("utf-8")


ASSET = "frontend/public/brand/saly/sbx-saly-login-bg.jpg"   # CHG-1053: extracted by the routine


def _pr(author="owner-user", body="- Pedido: `req-1400`\n- Ficha: `sbx_saly_login`"):
    return {"number": 77, "state": "open", "draft": True, "changed_files": 2, "body": body,
            "base": {"ref": "main", "repo": {"full_name": ai.REPOSITORY}},
            "head": {"ref": f"lf/ux/{FIXTURE}", "sha": HEAD, "repo": {"full_name": ai.REPOSITORY}},
            "user": {"login": author}, "labels": []}


def _issue(contract):
    cfg = ux_request.config()
    decision = {"outcome": "REQUIRED", "reason": "IMPLEMENTA_CON_PROTOTIPO", "mode": "SHADOW", "gaps": []}
    issue = ux_request.issue("req-1400", FIXTURE, contract, decision, cfg=cfg)
    return {"number": 9, "state": "open", "user": {"login": ai.BOT}, "title": issue["title"],
            "labels": [{"name": cfg["issue"]["label"]}], "body": issue["body"]}


class Api:
    def __init__(self, files: dict, issues: list, permission="admin", pr=None):
        self.files, self.issues, self.permission, self.pr = files, issues, permission, pr
        self.writes = []

    def pages(self, path, field, **_):
        if path.startswith("/issues?state=open&labels="):
            return copy.deepcopy(self.issues)
        if path.startswith("/pulls/") and path.endswith("/files"):
            return [{"filename": p} for p in self.files]
        if path.endswith("/check-runs"):
            return []
        raise AssertionError("unexpected pages " + path)

    def request(self, method, path, data=None):
        if method == "GET" and path.startswith("/collaborators/"):
            return {"permission": self.permission}
        if method == "GET" and path == "/contents/pilot/orchestrator/request_lifecycle_control.json?ref=main":
            from pilot.orchestrator.lifecycle_test_support import content
            return content({})
        if method == "GET" and path.startswith("/contents/"):
            name, ref = path[len("/contents/"):].split("?ref=")
            assert ref == HEAD, "the PR's blobs are read at its exact head"
            raw = self.files[name]
            return {"type": "file", "encoding": "base64", "size": len(raw),
                    "content": base64.b64encode(raw).decode("ascii")}
        if method == "GET" and path.startswith("/pulls/"):
            return copy.deepcopy(self.pr)
        if method == "POST":
            self.writes.append((path, data))
            return {}
        raise AssertionError("unexpected request " + method + " " + path)


@pytest.fixture()
def trusted_main(tmp_path, ficha, monkeypatch):
    """Main's ficha as the trusted checkout Policy C runs from."""
    document, pin = ficha
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True)
    (folder / "screen_contract.json").write_text(json.dumps(document), "utf-8")
    (folder / "SOURCE_PIN.json").write_text(json.dumps(pin), "utf-8")
    monkeypatch.setattr(ai, "_repository_root_on_path", lambda: tmp_path)
    return document["contract"], pin


def _files(contract, pin, *, auto=True):
    """CHG-1053: the PR never touches SOURCE_PIN.json; a new asset comes with its file."""
    raw = _spec(contract, auto=auto)
    return {SPEC: raw, SUITE: _suite(raw), **({} if auto else {ASSET: b"synthetic image bytes"})}


def test_ux_is_an_accepted_branch_family_notified_like_the_others():
    assert ai.accepted_branch_kind(f"lf/ux/{FIXTURE}") == "ux"
    assert should_notify(f"lf/ux/{FIXTURE}")
    for branch in ("lf/ux/", "lf/ux/Sbx", "lf/ux/a/b", "lf/ux/../x", "lf/uxx/a", "lf/ux/a-b"):
        assert ai.accepted_branch_kind(branch) is None, branch


def test_eligible_ux_pr_is_bound_to_its_open_request(trusted_main):
    contract, pin = trusted_main
    files = _files(contract, pin)
    api = Api(files, [_issue(contract)])
    assert ai.eligible_pr(_pr(), list(files), api=api) == "ux"
    assert ai.eligible_pr({**_pr(author=ai.BOT)}, list(files), api=api) == "ux"
    blocked = {
        "UX_REQUEST_UNVERIFIED": [
            lambda: ai.eligible_pr(_pr(), list(files), api=None),
            lambda: ai.eligible_pr(_pr(), list(files), api=Api(files, [])),
            lambda: ai.eligible_pr(_pr(body="sin pedido"), list(files), api=api),
            lambda: ai.eligible_pr(_pr(body="- Pedido: `req-1401`"), list(files), api=api),
            lambda: ai.eligible_pr(_pr(body="- Pedido: `req-1400`\n- Pedido: `req-1401`"), list(files), api=api)],
        "UX_AUTHOR_UNTRUSTED": [
            lambda: ai.eligible_pr(_pr(), list(files), api=Api(files, [_issue(contract)], permission="read")),
            lambda: ai.eligible_pr(_pr(author="bad user"), list(files), api=api)],
        "PR_PATH_PROHIBITED": [
            lambda: ai.eligible_pr({**_pr(), "changed_files": 3},
                                   list(files) + ["pilot/prototypes/sbx_saly_login.prototype.tar.age"], api=api)],
        "PR_PATH_NOT_ALLOWED": [
            lambda: ai.eligible_pr({**_pr(), "changed_files": 3},
                                   list(files) + [f"{FOLDER}/screen_contract.json"], api=api),
            lambda: ai.eligible_pr({**_pr(), "changed_files": 3}, list(files) + [PIN], api=api),   # CHG-1053
            lambda: ai.eligible_pr({**_pr(), "changed_files": 1}, [PIN], api=api)],
    }
    for code, calls in blocked.items():
        for call in calls:
            with pytest.raises(ai.PolicyBlocked, match=code):
                call()


def test_content_is_classified_with_trusted_main_and_head_blobs(trusted_main):
    contract, pin = trusted_main
    files = _files(contract, pin)
    assert ai.verify_ux_content(Api(files, []), _pr(), list(files)) == {"integration": "AUTO", "owner_reasons": []}
    owner = _files(contract, pin, auto=False)
    assert ai.verify_ux_content(Api(owner, []), _pr(), list(owner)) == {
        "integration": "OWNER_REQUIRED", "owner_reasons": ["ACTIVO_NUEVO:IMAGE:SBX-SALY-ASSET-LOGIN-BG"]}
    stale = {**files, SUITE: files[SUITE].replace(b'"cases"', b'"cases" ', 1)}
    with pytest.raises(ai.PolicyBlocked, match="UX_PR_VISUAL_TESTS_STALE"):
        ai.verify_ux_content(Api(stale, []), _pr(), list(stale))
    # CHG-1053: a PR that touches SOURCE_PIN.json (FixtureHost's closed list) is refused.
    pinned = {**files, PIN: json.dumps(pin).encode("utf-8")}
    with pytest.raises(ai.PolicyBlocked, match="PR_PATH_NOT_ALLOWED"):
        ai.verify_ux_content(Api(pinned, []), {**_pr(), "changed_files": 3}, list(pinned))


def test_unknown_ficha_blocks(trusted_main, tmp_path):
    contract, pin = trusted_main
    files = _files(contract, pin)
    (tmp_path / FOLDER / "screen_contract.json").unlink()
    with pytest.raises(ai.PolicyBlocked, match="UX_PR_FICHA_UNKNOWN"):
        ai.verify_ux_content(Api(files, []), _pr(), list(files))


def _evaluate(monkeypatch, files, issues):
    labeled = []
    pr = {**_pr(), "changed_files": len(files)}
    api = Api(files, issues, pr=pr)
    monkeypatch.setattr(ai, "validate_checks", lambda checks, head, required: {ai.STANDARDS_CHECK: 1})
    monkeypatch.setattr(ai, "require_c9_baseline", lambda api, job, head: labeled.append("c9"))
    return api, ai.evaluate_one(api, 77)


def test_auto_ux_pr_is_labeled_and_owner_required_one_is_not(trusted_main, monkeypatch):
    contract, pin = trusted_main
    api, result = _evaluate(monkeypatch, _files(contract, pin), [_issue(contract)])
    assert result == "LABEL_AND_TRAIN_DISPATCHED"
    assert [w[0] for w in api.writes] == ["/issues/77/labels", "/actions/workflows/sandbox-train.yml/dispatches"]
    with pytest.raises(ai.PolicyBlocked, match="UX_PR_OWNER_REQUIRED:ACTIVO_NUEVO:IMAGE:SBX-SALY-ASSET-LOGIN-BG"):
        _evaluate(monkeypatch, _files(contract, pin, auto=False), [_issue(contract)])


def test_every_other_family_is_unchanged():
    kinds = [k for k, _, _ in ai.BRANCH_RULES]
    # CHG-1110 appends the three closure families after ux.
    assert kinds == ["registration", "integration", "exam", "generated-t7", "implemented-registry",
                     "exam-retire", "request", "ux", "evidence", "chain-complete", "deploy-package"]
    assert ai.is_prohibited("pilot/prototypes/x.prototype.tar.age")
    assert not ai.is_prohibited(SPEC)


def test_owner_label_takes_the_owner_path_for_a_new_asset(trusted_main, monkeypatch):
    """OWNER_REQUIRED: the owner's ready-to-merge label is the approval (rule 3)."""
    contract, pin = trusted_main
    files = _files(contract, pin, auto=False)
    pr = {**_pr(), "changed_files": len(files), "labels": [{"name": ai.READY_LABEL}]}
    monkeypatch.setattr(ai, "labeled_bot_pr", lambda api, number, kind, branch: f"OWNER_PATH:{kind}")
    assert ai.evaluate_one(Api(files, [_issue(contract)], pr=pr), 77) == "OWNER_PATH:ux"
