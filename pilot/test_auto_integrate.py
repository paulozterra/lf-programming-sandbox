"""Offline policy C regression tests. No network or token."""
import base64
import sys
from pathlib import Path
import copy
import json
import unittest
from unittest.mock import patch

import auto_integrate as ai


# CHG-0877: p4-prioridad is retired on main. These fixtures still use it as an
# enrolled plan without an issue, exactly as before the retirement.
_ENROLLED = None


def setUpModule():
    global _ENROLLED
    from pilot.orchestrator.lifecycle_test_support import enrolled_synthetic
    _ENROLLED = enrolled_synthetic("p4-prioridad")
    _ENROLLED.__enter__()


def tearDownModule():
    _ENROLLED.__exit__(None, None, None)


HEAD = "a" * 40
RUN = 43317808597

def pr(kind="integration"):
    return {
        "number": 129, "state": "open", "draft": True, "changed_files": 2,
        "base": {"ref": "main", "repo": {"full_name": ai.REPOSITORY}},
        "head": {"ref": ("lf/native-registration/p4be-aaaaaaaaaaaa" if kind == "registration"
                         else "lf/native-" + kind + "/p4be-run-" + str(RUN)), "sha": HEAD,
                 "repo": {"full_name": ai.REPOSITORY}},
        "user": {"login": ai.BOT}, "labels": [],
        "body": "Task: p4be · run: " + str(RUN),
    }

def paths():
    return ["apps/time-service/src/main/java/lf/sandbox/time/auth/AuthService.java",
            "standards/changes/CHG-0085.json"]

def checks():
    return [{"id": i+100, "name": name, "head_sha": HEAD, "status": "completed",
             "conclusion": "success", "app": {"slug": "github-actions"}}
            for i, name in enumerate(ai.REQUIRED)]

def baseline_job(job_id, head=None, conclusion="success"):
    """CHG-0838: the standards job of checks() ran the C9 baseline step."""
    return {"id": job_id, "head_sha": head or HEAD,
            "steps": [{"name": "Circuito C9: baseline D11 (PR y CI despachado de una rama de PR)",
                       "status": "completed", "conclusion": conclusion}]}

def proof(attempt):
    return {"task_id": "p4be", "attempt": attempt, "run_id": RUN,
            "task_pack_sha256": "1" * 64}

def status(attempt):
    return {"schema_version": "LF_NATIVE_RESULT_SUMMARY_V1",
            "task_id": "p4be", "attempt": attempt,
            "task_pack_sha256": "1" * 64, "status": "PASS",
            "production_authority": False, "receipt_authenticated": False,
            "authority": "REAL_SANDBOX_UNAUTHENTICATED"}

def native_run():
    return {"id": RUN, "conclusion": "success", "status": "completed",
            "repository": {"full_name": ai.REPOSITORY}, "head_branch": "main",
            "path": ai.NATIVE_WORKFLOW, "event": "workflow_run", "run_attempt": 1}

def chg():
    return {"schema_version": "LF_STANDARD_CHANGE_V1", "change_id": "CHG-0085",
            "title": "CP3.5: integración verificada nativa p4be (run " + str(RUN) + ")",
            "reason": "Parche nativo PASS " + str(RUN)}

class FakeAPI:
    def __init__(self, item, files, runs):
        self.item, self.files, self.runs = item, files, runs
        self.writes = []
    def pages(self, path, field):
        if path.startswith("/pulls/") and path.endswith("/files"):
            return [{"filename": p} for p in self.files]
        if path.endswith("/check-runs"):
            return self.runs
        if path.endswith("/comments"):
            return []
        raise AssertionError("unexpected pages " + path)
    def request(self, method, path, data=None):
        if method == "GET" and path.startswith("/pulls/"):
            return copy.deepcopy(self.item)
        if method == "GET" and path == "/contents/pilot/orchestrator/request_lifecycle_control.json?ref=main":
            from pilot.orchestrator.lifecycle_test_support import content
            return content({})
        if method == "GET" and path.startswith("/contents/"):
            b = json.dumps(chg()).encode("utf-8")
            return {"type": "file", "size": len(b), "encoding": "base64",
                    "content": base64.b64encode(b).decode("ascii")}
        if method == "GET" and path.startswith("/actions/runs/"):
            return native_run()
        if method == "GET" and path.startswith("/actions/jobs/"):
            return baseline_job(int(path.rsplit("/", 1)[1]))
        if method == "POST":
            self.writes.append((path, data))
            return {}
        raise AssertionError("unexpected request " + method + path)

class PolicyTests(unittest.TestCase):
    def blocked(self, reason, fn):
        with self.assertRaisesRegex(ai.PolicyBlocked, reason):
            fn()

    def test_t9_bot_request_closed_paths(self):
        item = pr()
        item["head"]["ref"] = "lf/request/req-159"
        allowed = ["pilot/runs/req-159/request.md",
                   "pilot/runs/req-159/request_meta.json"]
        self.assertEqual(ai.eligible_pr(item, allowed), "request")
        self.blocked("PR_PATH_NOT_ALLOWED",
                     lambda: ai.eligible_pr(item, allowed + ["pilot/runs/req-159/state.json"]))
        self.blocked("PR_PATH_NOT_ALLOWED",
                     lambda: ai.eligible_pr(item, [allowed[0], "pilot/runs/req-160/request_meta.json"]))
        item["user"]["login"] = "human"
        self.blocked("PR_UNTRUSTED", lambda: ai.eligible_pr(item, allowed))

    def test_t9_modified_request_blocks_before_label(self):
        item = pr()
        item["head"]["ref"] = "lf/request/req-159"
        files = ["pilot/runs/req-159/request.md",
                 "pilot/runs/req-159/request_meta.json"]
        class Tampered(FakeAPI):
            def request(self, method, path, data=None):
                from pilot.orchestrator.lifecycle_test_support import CONTROL
                if method == "GET" and path == f"/contents/{CONTROL}?ref=main":
                    return super().request(method, path, data)
                if method == "GET" and path == "/issues/159":
                    return {"number": 159, "state": "open", "user": {"login": "paulozterra"},
                            "created_at": "2026-11-14T15:00:00Z",
                            "body": "### Pedido\n\nOriginal"}
                if method == "GET" and path == "/collaborators/paulozterra/permission":
                    return {"permission": "admin"}
                if method == "GET" and (path == "/git/ref/heads/main" or (path.startswith("/contents/") and path.endswith("?ref="+"e"*40))):
                    from pilot.orchestrator.lifecycle_test_support import main_response
                    return main_response(path.lstrip("/"))
                if method == "GET" and path.startswith("/contents/"):
                    raw = b"tampered"
                    return {"type": "file", "size": len(raw), "encoding": "base64",
                            "content": base64.b64encode(raw).decode("ascii")}
                return super().request(method, path, data)
        fake = Tampered(item, files, checks())
        self.blocked("PEDIDO_CONTENIDO_MODIFICADO", lambda: ai.evaluate_one(fake, 159))
        self.assertFalse(fake.writes)

    def test_foreign_branch(self):
        item = pr()
        item["head"]["ref"] = "feature/manual"
        self.blocked("PR_BRANCH_NOT_ALLOWED", lambda: ai.eligible_pr(item, paths()))

    def test_forbidden_paths(self):
        for path in (".github/workflows/ci.yml", "pilot/sandbox_train.py",
                     "pilot/holdouts/f5.age", "standards/tools/changes.py",
                     "vendor/pkg", "pilot/orchestrator/plan_lots.py",
                     "pilot/auto_integrate.py"):
            with self.subTest(path=path):
                self.blocked("PR_PATH_PROHIBITED",
                             lambda: ai.eligible_pr(pr(), [path, paths()[1]]))

    def test_author_not_bot(self):
        item = pr()
        item["user"]["login"] = "paulozterra"
        self.blocked("PR_UNTRUSTED", lambda: ai.eligible_pr(item, paths()))

    def test_red_and_stale_checks(self):
        bad = checks()
        bad[0]["conclusion"] = "failure"
        self.blocked("CHECKS_NOT_GREEN", lambda: ai.validate_checks(bad, HEAD))
        stale = checks()
        stale[0]["head_sha"] = "b" * 40
        self.blocked("CHECKS_MISSING", lambda: ai.validate_checks(stale, HEAD))
        newer = checks() + [{**checks()[0], "id": 400, "conclusion": "failure"}]
        self.blocked("CHECKS_NOT_GREEN", lambda: ai.validate_checks(newer, HEAD))

    def test_policy_c_ignores_unexecuted_newer_checks_but_not_executed_failure(self):
        green = checks()
        ghosts = [{**green[0], "id": 999, "conclusion": "action_required"},
                  {**green[1], "id": 998, "conclusion": "skipped"},
                  {**green[2], "id": 997, "conclusion": "neutral"},
                  {**green[3], "id": 996, "conclusion": "cancelled"}]
        result = ai.validate_checks(green + ghosts, HEAD)
        self.assertEqual(result[green[0]["name"]], green[0]["id"])
        self.assertEqual(result[green[3]["name"]], green[3]["id"])
        red = [{**green[0], "id": 1000, "conclusion": "failure"}]
        self.blocked("CHECKS_NOT_GREEN",
                     lambda: ai.validate_checks(green + ghosts + red, HEAD))

    def test_attempt_three_comment_and_no_label(self):
        api = FakeAPI(pr(), paths(), checks())
        with patch.object(ai, "artifact_json", side_effect=[proof(3), status(3)]):
            self.blocked("ATTEMPT_3_REQUIRES_HUMAN", lambda: ai.evaluate_one(api, 129))
        self.assertEqual(api.writes,
                         [("/issues/129/comments", {"body": ai.HUMAN_COMMENT})])

    def test_valid_registration_label_and_train_dispatch(self):
        api = FakeAPI(pr("registration"), paths(), checks())
        self.assertEqual(ai.evaluate_one(api, 129), "LABEL_AND_TRAIN_DISPATCHED")
        self.assertEqual(api.writes, [
            ("/issues/129/labels", {"labels": ["ready-to-merge"]}),
            ("/actions/workflows/sandbox-train.yml/dispatches",
             {"ref": "main", "inputs": {"pr_number": "129"}})])

    def test_valid_integration_attempts_one_and_two(self):
        for attempt in (1, 2):
            api = FakeAPI(pr(), paths(), checks())
            with patch.object(ai, "artifact_json",
                              side_effect=[proof(attempt), status(attempt)]):
                self.assertEqual(ai.evaluate_one(api, 129),
                                 "LABEL_AND_TRAIN_DISPATCHED")
            self.assertEqual(len(api.writes), 2)

    def test_chg_run_mismatch(self):
        bad = chg()
        bad["title"] = "no run"
        self.blocked("INTEGRATION_CHG_RUN_MISMATCH",
                     lambda: ai.native_run_reference(pr()["body"], bad))

    def test_redirect_strips_token_and_disallows_http(self):
        import urllib.request
        req = urllib.request.Request(
            "https://api.github.com/repos/example/repo/actions/artifacts/123/zip",
            headers={"Authorization": "Bearer secret"})
        handler = ai.SafeRedirect()
        redirected = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://pipelines.actions.githubusercontent.com/download")
        self.assertIsNone(redirected.get_header("Authorization"))
        self.blocked("UNSAFE_API_REDIRECT",
                     lambda: handler.redirect_request(
                         req, None, 302, "Found", {}, "http://example.org/downgrade"))

    def test_trigger_ci_cp35_and_fork(self):
        trigger = {"status": "completed", "conclusion": "success",
                   "repository": {"full_name": ai.REPOSITORY},
                   "head_repository": {"full_name": ai.REPOSITORY},
                   "head_branch": "lf/native-integration/f5", "event": "pull_request",
                   "run_attempt": 1, "path": ".github/workflows/ci.yml",
                   "name": "ci"}
        self.assertEqual(ai.verify_trigger(trigger), trigger["path"])
        trigger["path"] = ".github/workflows/native-verified-integration.yml"
        trigger["name"] = "CP3.5 native verified patch to draft PR"
        trigger["head_branch"] = "main"
        trigger["event"] = "workflow_run"
        self.assertEqual(ai.verify_trigger(trigger), trigger["path"])
        trigger["head_repository"]["full_name"] = "someone/fork"
        self.blocked("TRIGGER_NOT_TRUSTED", lambda: ai.verify_trigger(trigger))

class T7GeneratedPolicyTests(unittest.TestCase):
    """Policy C uses the same authorize/check/label/Train flow as native PRs."""

    def generated_checks(self):
        return checks() + [{"id": 500, "name": "T7 generated content byte equality",
                            "head_sha": HEAD, "status": "completed",
                            "conclusion": "success", "app": {"slug": "github-actions"}}]

    def generated(self, family, paths):
        obj = pr("registration")
        obj["head"]["ref"] = family + "/" + HEAD[:12]
        obj["changed_files"] = len(paths)
        return obj

    def test_generated_prs_label_and_dispatch_without_manual_label(self):
        cases = [
            ("lf/generated-t7", ["pilot/runs/p4-prioridad/analysis.json",
                                  "pilot/runs/p4-prioridad/state.json",
                                  "pilot/runs/p4-prioridad/chain_plan.json",
                                  "pilot/runs/p4-prioridad/templates/module.skeleton.json"]),
            ("lf/implemented-registry", ["pilot/registry/implemented.json"]),
        ]
        for family, allowed in cases:
            with self.subTest(family=family):
                item = self.generated(family, allowed)
                api = FakeAPI(item, allowed, self.generated_checks())
                with patch.object(ai, "verify_generated_content") as validate, \
                     patch.object(ai, "recover_stale_generated", return_value=None):
                    self.assertEqual(ai.evaluate_one(api, 129),
                                     "LABEL_AND_TRAIN_DISPATCHED")
                    validate.assert_called_once()
                self.assertEqual(api.writes[0][0], "/issues/129/labels")
                self.assertEqual(api.writes[1][0],
                                 "/actions/workflows/sandbox-train.yml/dispatches")

    def test_generated_requires_additional_exact_head_ci_check(self):
        allowed = ["pilot/registry/implemented.json"]
        item = self.generated("lf/implemented-registry", allowed)
        api = FakeAPI(item, allowed, checks())
        with patch.object(ai, "verify_generated_content"):
            with self.assertRaisesRegex(ai.PolicyBlocked, "CHECKS_MISSING"):
                ai.evaluate_one(api, 129)
        self.assertEqual(api.writes, [])

    def test_extra_paths_and_human_author_block_before_label(self):
        for family, allowed in (
            ("lf/generated-t7", ["pilot/runs/p4-prioridad/analysis.json"]),
            ("lf/implemented-registry", ["pilot/registry/implemented.json"]),
        ):
            with self.subTest(family=family):
                extra = allowed + ["pilot/orchestrator/chain_plans/sample.json"]
                item = self.generated(family, extra)
                with self.assertRaisesRegex(ai.PolicyBlocked, "PR_PATH_NOT_ALLOWED"):
                    ai.eligible_pr(item, extra)
                item = self.generated(family, allowed)
                item["user"]["login"] = "human"
                with self.assertRaisesRegex(ai.PolicyBlocked, "PR_AUTHOR_NOT_BOT"):
                    ai.eligible_pr(item, allowed)

    def test_renamed_source_path_is_not_accepted_as_generated(self):
        allowed = ["pilot/registry/implemented.json"]
        item = self.generated("lf/implemented-registry", allowed)
        api = FakeAPI(item, allowed, self.generated_checks())
        real_pages = api.pages
        def renamed(path, field):
            if path.endswith("/files"):
                return [{"filename": allowed[0], "status": "renamed",
                         "previous_filename": "pilot/orchestrator/config.py"}]
            return real_pages(path, field)
        api.pages = renamed
        with self.assertRaisesRegex(ai.PolicyBlocked, "PR_PATH_NOT_ALLOWED"):
            ai.evaluate_one(api, 129)
        self.assertEqual(api.writes, [])

    def test_tampered_registry_bytes_block_automatic_label(self):
        registry_paths = ["pilot/registry/implemented.json"]
        item = self.generated("lf/implemented-registry", registry_paths)
        api = FakeAPI(item, registry_paths, checks())
        from types import SimpleNamespace
        with patch.object(ai.subprocess, "run", return_value=SimpleNamespace(
                     stdout=HEAD + "\n")):
            with patch("pilot.orchestrator.implemented_registry.reconstruct",
                       return_value={"schema_version": "T7_IMPLEMENTED_REGISTRY_V1",
                                     "source_main_sha": HEAD, "entries": []}):
                with patch.object(ai, "_content", return_value=b'{"tampered":true}\n'):
                    with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
                        ai.evaluate_one(api, 129)
        self.assertEqual(api.writes, [])

    def _registry_check(self, proposed_obj, *, ancestor=True, raw=None):
        import json as _json
        from types import SimpleNamespace
        registry_paths = ["pilot/registry/implemented.json"]
        item = self.generated("lf/implemented-registry", registry_paths)
        item["head"]["ref"] = "lf/implemented-registry/" + "b" * 12   # older main
        api = FakeAPI(item, registry_paths, checks())
        current = {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1",
                   "source_main_sha": HEAD, "entries": [{"request": "req-1"}]}
        if raw is None:
            raw = (_json.dumps(proposed_obj, sort_keys=True, ensure_ascii=False, indent=2)
                   + "\n").encode()
        def fake_run(args, **kw):
            if "merge-base" in args:
                return SimpleNamespace(returncode=0 if ancestor else 1, stdout="")
            return SimpleNamespace(stdout=HEAD + "\n", returncode=0)
        with patch.object(ai.subprocess, "run", side_effect=fake_run), \
             patch("pilot.orchestrator.implemented_registry.reconstruct", return_value=current), \
             patch.object(ai, "_content", return_value=raw):
            ai.verify_generated_content(api, item, registry_paths, "implemented-registry")

    def test_registry_draft_from_older_main_with_same_entries_is_valid(self):
        older = {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1",
                 "source_main_sha": "b" * 40, "entries": [{"request": "req-1"}]}
        self._registry_check(older)

    def test_registry_draft_with_other_entries_or_unrelated_base_blocks(self):
        other = {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1",
                 "source_main_sha": "b" * 40, "entries": []}
        with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
            self._registry_check(other)
        same = dict(other, entries=[{"request": "req-1"}])
        with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
            self._registry_check(same, ancestor=False)
        with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
            self._registry_check(same, raw=b'{"entries":[{"request":"req-1"}],"schema_version":"T7_IMPLEMENTED_REGISTRY_V1","source_main_sha":"' + b"b" * 40 + b'"}')

    def test_generated_analysis_drift_blocks_without_label(self):
        allowed = ["pilot/runs/p4-prioridad/analysis.json"]
        item = self.generated("lf/generated-t7", allowed)
        api = FakeAPI(item, allowed, self.generated_checks())
        from types import SimpleNamespace
        class FakeFixture:
            def __init__(self, where):
                self.where = where
            def __enter__(self):
                return self.where
            def __exit__(self, *exc):
                return False
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            stage = __import__("pathlib").Path(tmp)
            outputs = iter([SimpleNamespace(stdout=HEAD + "\n", returncode=0),
                            SimpleNamespace(stdout=b"request SCREEN-A\n", returncode=0)])
            def run_f4(root, slug, fixtures, finding_areas=None):
                folder = root / "pilot/runs" / slug
                (folder / "analysis.json").write_bytes(b'{"trusted":true}\n')
            with patch.object(ai.subprocess, "run", side_effect=lambda *a, **kw: next(outputs)):
                with patch("analysis.host.request_catalog.resolve",
                           return_value=("SCREEN-A", stage)):
                    with patch("analysis.host.run_a1_a9_fixture.run_f4",
                               side_effect=run_f4):
                        with patch.object(ai, "_content",
                                          return_value=b'{"tampered":true}\n'):
                            with patch.object(ai, "recover_stale_generated", return_value=None), \
                                 self.assertRaisesRegex(ai.PolicyBlocked,
                                                       "GENERATED_CONTENT_DRIFT"):
                                ai.evaluate_one(api, 129)
        self.assertEqual(api.writes, [])

    def _t7_finding_policy_check(self, alter=lambda policy: policy, *, ancestor=True,
                                 recomputed=None):
        """CHG-0788: verify_generated_content on a T7 PR whose reuse_assessment.json
        carries a finding_policy. Reaching request_meta.json means the policy check
        passed; GENERATED_CONTENT_DRIFT before that means it blocked."""
        from types import SimpleNamespace
        import tempfile
        from pilot.orchestrator.reuse_assessment import finding_policy
        slug = "req-9"
        paths = [f"pilot/runs/{slug}/{name}"
                 for name in ("analysis.json", "reuse_assessment.json", "ANALYSIS_REPORT.md")]
        item = self.generated("lf/generated-t7", paths)
        api = FakeAPI(item, paths, self.generated_checks())
        collected = {"cutoff_commit": "c" * 40, "invalid_reports": [], "closed": [],
                     "informed": [],
                     "defects": [{"finding": "req-1:F-T", "rule_code": "SBX-X-R-T",
                                  "report": "pilot/runs/req-1/audit/report.json",
                                  "blob": "b" * 40, "area": "BACKEND", "problem": None,
                                  "file": "apps/time-service/src/main/java/X.java"}]}
        analysis = b'{"applicable_rules":[{"rule_code":"SBX-X-R-T"}]}\n'
        policy = alter(copy.deepcopy(finding_policy(collected, {"SBX-X-R-T"})[0]))
        reuse = json.dumps({"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [],
                            "finding_policy": policy}).encode()
        calls = self.last_calls = {"collect": [], "areas": []}

        class Reached(Exception):
            pass

        def fake_run(args, **kw):
            if "merge-base" in args:
                return SimpleNamespace(returncode=0 if ancestor else 1, stdout="")
            if args[:2] == ["git", "rev-parse"]:
                return SimpleNamespace(stdout=HEAD + "\n", returncode=0)
            if args[:2] == ["git", "show"] and args[2].endswith("/request.md"):
                return SimpleNamespace(stdout=b"request SCREEN-A\n", returncode=0)
            raise Reached(args)

        def run_f4(root, slug, fixtures, finding_areas=None):
            calls["areas"].append(finding_areas)
            (root / ai.storage()["requests_root"] / slug / "analysis.json").write_bytes(analysis)

        def collect(root, commit, request):
            calls["collect"].append(commit)
            return recomputed if recomputed is not None else collected

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ai.subprocess, "run", side_effect=fake_run),                  patch("analysis.host.request_catalog.resolve",
                       return_value=("SCREEN-A", Path(tmp))),                  patch("analysis.host.run_a1_a9_fixture.run_f4", side_effect=run_f4),                  patch("pilot.orchestrator.reuse_assessment.collect_findings",
                       side_effect=collect),                  patch.object(ai, "_content",
                              side_effect=lambda api, path, head:
                              reuse if path.endswith("reuse_assessment.json") else analysis):
                try:
                    ai.verify_generated_content(api, item, paths, "generated-t7")
                except Reached:
                    calls["passed_policy"] = True
        return calls

    def test_t7_finding_policy_recomputed_on_main_passes(self):
        calls = self._t7_finding_policy_check()
        self.assertTrue(calls.get("passed_policy"))
        self.assertEqual(calls["collect"], ["c" * 40])
        self.assertEqual(calls["areas"], [[{"rule_code": "SBX-X-R-T", "area": "BACKEND"}]])

    def test_t7_finding_policy_cutoff_not_on_main_blocks(self):
        for kwargs in ({"ancestor": False},
                       {"alter": lambda p: dict(p, cutoff_commit="not-a-sha")},
                       {"alter": lambda p: dict(p, cutoff_commit=None)}):
            with self.subTest(kwargs=sorted(kwargs)):
                with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
                    self._t7_finding_policy_check(**kwargs)
                # Blocked before reading any finding or running A9.
                self.assertEqual(self.last_calls, {"collect": [], "areas": []})

    def test_t7_finding_policy_with_altered_open_defects_blocks(self):
        alterations = (
            lambda p: dict(p, open_defects=[]),
            lambda p: dict(p, open_defects=[dict(p["open_defects"][0], area="FRONTEND")]),
            lambda p: dict(p, open_defects=[dict(p["open_defects"][0],
                                                 file="frontend/src/app/x/page.tsx")]),
        )
        for index, alter in enumerate(alterations):
            with self.subTest(alteration=index):
                with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
                    self._t7_finding_policy_check(alter)
                # Blocked at the policy comparison, after A9 was regenerated.
                self.assertEqual(self.last_calls["collect"], ["c" * 40])
                self.assertEqual(len(self.last_calls["areas"]), 1)
                self.assertNotIn("passed_policy", self.last_calls)

    def test_t7_finding_policy_different_from_recomputed_blocks(self):
        # Same cutoff, but trusted main's reports give another policy: the
        # candidate's copy is never trusted as sent.
        recomputed = {"cutoff_commit": "c" * 40, "invalid_reports": [], "informed": [],
                      "defects": [], "closed": [{"finding": "req-1:F-T",
                                                 "rule_code": "SBX-X-R-T"}]}
        for kwargs in ({"recomputed": recomputed},
                       {"alter": lambda p: dict(p, closed=["req-1:F-T"])},
                       {"alter": lambda p: dict(p, reports={})},
                       {"alter": lambda p: dict(p, version="OTHER")}):
            with self.subTest(kwargs=sorted(kwargs)):
                with self.assertRaisesRegex(ai.PolicyBlocked, "GENERATED_CONTENT_DRIFT"):
                    self._t7_finding_policy_check(**kwargs)
                self.assertEqual(self.last_calls["collect"], ["c" * 40])
                self.assertEqual(len(self.last_calls["areas"]), 1)
                self.assertNotIn("passed_policy", self.last_calls)

    def test_generated_commit_is_reported_automatic(self):
        from orchestrator.intervention_report import (
            actor, classify, scope_paths, BOT_EMAIL,
        )
        self.assertEqual(actor(BOT_EMAIL, "github-actions[bot]"), "BOT")
        with patch("orchestrator.intervention_report.write_paths", return_value=[]):
            self.assertIn("pilot/registry/implemented.json",
                          scope_paths("p4-prioridad", [], rev="HEAD"))
        for path in ("pilot/runs/p4-prioridad/analysis.json",
                     "pilot/runs/p4-prioridad/chain_plan.json",
                     "pilot/registry/implemented.json"):
            self.assertEqual(classify(path, "BOT", "p4-prioridad")[0], "AUTOMATIC")


class C9BaselineGate(unittest.TestCase):
    """CHG-0838: Policy C requires the C9 baseline step in the standards job."""

    def api_with_job(self, job):
        class Api(FakeAPI):
            def request(self, method, path, data=None):
                if method == "GET" and path.startswith("/actions/jobs/"):
                    return copy.deepcopy(job)
                return super().request(method, path, data)
        return Api(pr("registration"), paths(), checks())

    def standards_job_id(self):
        return checks()[ai.REQUIRED.index(ai.STANDARDS_CHECK)]["id"]

    def test_green_baseline_step_allows_the_label(self):
        api = self.api_with_job(baseline_job(self.standards_job_id()))
        self.assertEqual(ai.evaluate_one(api, 129), "LABEL_AND_TRAIN_DISPATCHED")

    def test_skipped_or_missing_step_blocks_without_label(self):
        # Real #1148 shape: its dispatched CI skipped the pull_request-only step.
        job_id = self.standards_job_id()
        skipped = baseline_job(job_id, conclusion="skipped")
        missing = dict(baseline_job(job_id), steps=[{"name": "C6", "status": "completed",
                                                     "conclusion": "success"}])
        for job in (skipped, missing):
            api = self.api_with_job(job)
            with self.assertRaisesRegex(ai.PolicyBlocked, "C9_BASELINE_NOT_RUN"):
                ai.evaluate_one(api, 129)
            self.assertEqual(api.writes, [])

    def test_failed_step_blocks_without_label(self):
        api = self.api_with_job(baseline_job(self.standards_job_id(), conclusion="failure"))
        with self.assertRaisesRegex(ai.PolicyBlocked, "C9_BASELINE_NOT_GREEN"):
            ai.evaluate_one(api, 129)
        self.assertEqual(api.writes, [])

    def test_job_of_another_head_or_id_does_not_count(self):
        job_id = self.standards_job_id()
        for job in (baseline_job(job_id, head="b" * 40), baseline_job(job_id + 1), {}):
            api = self.api_with_job(job)
            with self.assertRaisesRegex(ai.PolicyBlocked, "C9_BASELINE_NOT_RUN"):
                ai.evaluate_one(api, 129)
            self.assertEqual(api.writes, [])

    def test_ci_runs_the_step_on_dispatched_pr_branches_with_main_as_base(self):
        import yaml
        ci = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml")
                            .read_text(encoding="utf-8"))
        job = ci["jobs"]["standards-catalog"]
        self.assertEqual(job["name"], ai.STANDARDS_CHECK)
        steps = [s for s in job["steps"] if str(s.get("name", "")).startswith(ai.C9_BASELINE_STEP)]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["if"], "github.event_name == 'pull_request' || "
                         "(github.event_name == 'workflow_dispatch' && github.ref_name != 'main')")
        self.assertEqual(steps[0]["run"], "python3 standards/tools/changes.py baseline-check "
                         "--base \"origin/${{ github.base_ref || 'main' }}\"")


if __name__ == "__main__":
    unittest.main()


class ScriptImportPathTest(unittest.TestCase):
    """Policy C runs as `python3 pilot/...`; the trusted generators it imports
    live in repo-root packages, so a fresh interpreter must resolve them."""

    def test_generator_packages_import_from_script_entrypoint(self):
        import subprocess as sp
        root = Path(__file__).resolve().parents[1]
        code = ("import runpy,sys;sys.argv=['x'];"
                "g=runpy.run_path('pilot/auto_integrate.py');"
                "import inspect;src=inspect.getsource(g['verify_generated_content']);"
                "assert 'sys.path.insert' in src;"
                "sys.path.insert(0,'.');"
                "import pilot.orchestrator.implemented_registry")
        r = sp.run([sys.executable, "-I", "-c", code], cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class ScheduledSweepTest(unittest.TestCase):
    """Bot-dispatched ci emits no workflow_run, so a schedule must sweep."""

    def test_scheduled_sweep_skips_trigger_and_still_evaluates(self):
        api = FakeAPI(pr("registration"), paths(), checks())
        with patch.object(ai, "evaluate_one", return_value="LABEL_AND_TRAIN_DISPATCHED") as ev:
            out = ai.run(api, None, numbers=[129], scheduled=True)
        ev.assert_called_once_with(api, 129)
        self.assertEqual(out, [{"pr": 129, "decision": "LABEL_AND_TRAIN_DISPATCHED"}])

    def test_unscheduled_without_trigger_still_blocks(self):
        with self.assertRaises(ai.PolicyBlocked):
            ai.run(FakeAPI(pr("registration"), paths(), checks()), None, numbers=[129])


class ApiBodyLimitTests(unittest.TestCase):
    def test_policy_c_reads_as_much_as_the_registry_reconstruction(self):
        # A page of 100 closed PRs exceeds 1.5 MB; both readers share 5 MB.
        self.assertEqual(ai.MAX_API_BODY, 5_000_000)
        import inspect
        from pilot.orchestrator import implemented_registry as reg
        self.assertIn("read(5_000_001)", inspect.getsource(reg))


class RegistryCheckRerunTests(unittest.TestCase):
    def row(self, i, conclusion, started):
        return {"id": i, "name": "T7 generated content byte equality", "head_sha": HEAD,
                "status": "completed", "conclusion": conclusion, "started_at": started}

    def test_failed_check_is_rerun_until_the_cap(self):
        self.assertEqual(ai.registry_check_rerun([self.row(1, "failure", "1")], HEAD), 1)
        self.assertIsNone(ai.registry_check_rerun(
            [self.row(1, "failure", "1"), self.row(2, "success", "2")], HEAD))
        capped = [self.row(i, "failure", str(i)) for i in range(ai.MAX_REGISTRY_CHECK_FAILURES)]
        self.assertIsNone(ai.registry_check_rerun(capped, HEAD))
        self.assertIsNone(ai.registry_check_rerun([], HEAD))


class ExamRetireTests(unittest.TestCase):
    def pr(self, task="req1backend2", n=3):
        obj = pr("registration")
        obj["head"]["ref"] = "lf/exam-retire/" + task + "-" + HEAD[:12]
        obj["changed_files"] = n
        return obj

    PATHS = ["pilot/holdouts/req1backend2.oracle.json.age",
             "pilot/holdouts/req1backend2.reference.json.age",
             "pilot/runs/req-1/claude_meta/req1backend2.json"]

    def test_only_the_tasks_exam_files_are_eligible(self):
        self.assertEqual(ai.eligible_pr(self.pr(), self.PATHS), "exam-retire")
        for extra in (["pilot/orchestrator/chain_lots.py"],
                      ["pilot/holdouts/req1frontend4.oracle.json.age"]):
            with self.assertRaisesRegex(ai.PolicyBlocked, "PR_PATH_NOT_ALLOWED"):
                ai.eligible_pr(self.pr(n=4), self.PATHS + extra)
        with self.assertRaisesRegex(ai.PolicyBlocked, "PR_PATH_NOT_ALLOWED"):
            ai.eligible_pr(self.pr(n=2), self.PATHS[1:])      # oracle must be retired
        human = self.pr(); human["user"]["login"] = "human"
        with self.assertRaises(ai.PolicyBlocked):
            ai.eligible_pr(human, self.PATHS)

    def test_retire_must_delete_only(self):
        class Api:
            def pages(self, path, field):
                return [{"filename": "pilot/holdouts/req1backend2.oracle.json.age",
                         "status": "modified"}]
        with self.assertRaisesRegex(ai.PolicyBlocked, "EXAM_RETIRE_NOT_DELETION_ONLY"):
            ai.verify_exam_retire(Api(), 1, self.pr(), self.PATHS)

    def test_retire_reason_is_the_commit_trailer(self):
        """CHG-0897: policy C reads the cause from the retire PR's commit."""
        from pilot.orchestrator.stale_exam import REASON_TRAILER
        class Api:
            def __init__(self, message):
                self.message = message
            def pages(self, path, field):
                assert path == "/pulls/7/commits"
                return [{"commit": {"message": self.message}}]
        hidden = "REHEARSAL_FAIL:HIDDEN_ORACLE_FAILED"
        self.assertEqual(ai.retire_pr_reason(
            Api("[E2] retiro\n\n" + REASON_TRAILER + hidden), 7), hidden)
        self.assertIsNone(ai.retire_pr_reason(Api("[E2] retiro"), 7))
        self.assertIsNone(ai.retire_pr_reason(Api(REASON_TRAILER + "rm -rf `x`"), 7))


class ClosedPullsBoundTests(unittest.TestCase):
    """CHG-0798: the closed-PR listing uses the shared 20-page bound and still
    fails closed on a full last page, with its real code (never hidden)."""

    def api(self, last_page_rows):
        api = ai.GitHub("token")
        calls = []
        def request(method, path, data=None, *, raw=False):
            calls.append(path)
            page = int(path.rsplit("page=", 1)[1])
            size = 100 if page < ai_bound() else last_page_rows
            return [{"number": page * 1000 + i, "merged_at": None} for i in range(size)]
        api.request = request
        return api, calls

    def test_policy_c_uses_the_shared_bound_and_other_lists_keep_theirs(self):
        from pilot.orchestrator import implemented_registry as reg
        self.assertEqual(reg.CLOSED_PULLS_MAX_PAGES, 20)
        self.assertEqual(ai.MAX_PAGES, 10)
        import inspect
        source = inspect.getsource(ai.verify_generated_content)
        self.assertIn("max_pages=CLOSED_PULLS_MAX_PAGES", source)

    def test_closed_pulls_partial_last_page_is_complete(self):
        from pilot.orchestrator.implemented_registry import CLOSED_PULLS
        api, calls = self.api(4)
        rows = api.pages("/" + CLOSED_PULLS, None, max_pages=ai_bound())
        self.assertEqual(len(rows), (ai_bound() - 1) * 100 + 4)
        self.assertEqual(len(calls), ai_bound())

    def test_closed_pulls_full_bound_still_blocks(self):
        from types import SimpleNamespace
        from pilot.orchestrator import implemented_registry as reg
        api, calls = self.api(100)
        item = T7GeneratedPolicyTests().generated(
            "lf/implemented-registry", ["pilot/registry/implemented.json"])
        def reconstruct(root, main, reader):
            return reader(1)   # the first read triggers the one listing
        with patch.object(ai.subprocess, "run",
                          return_value=SimpleNamespace(stdout=HEAD, returncode=0)), \
             patch.object(reg, "reconstruct", side_effect=reconstruct):
            with self.assertRaisesRegex(
                    ai.PolicyBlocked,
                    r"\AREGISTRY_PR_LIST_BLOCKED:API_PAGINATION_LIMIT\Z"):
                ai.verify_generated_content(
                    api, item, ["pilot/registry/implemented.json"], "implemented-registry")
        self.assertEqual(len(calls), ai_bound())


def ai_bound():
    from pilot.orchestrator.implemented_registry import CLOSED_PULLS_MAX_PAGES
    return CLOSED_PULLS_MAX_PAGES
