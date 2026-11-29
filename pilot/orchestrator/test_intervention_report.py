"""Offline tests for T0 intervention_report (synthetic git repos)."""
import importlib.util
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")
CLAUDE = ("Claude", "noreply@anthropic.com")
PAULO = ("Pauloz", "66433825+paulozterra@users.noreply.github.com")


def load(root):
    spec = importlib.util.spec_from_file_location("ir_t", HERE / "intervention_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ROOT = root
    return mod


class Repo:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        self.commit(PAULO, {"README.md": "base\n"})

    def commit(self, who, files):
        for path, text in files.items():
            p = self.root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        env = dict(os.environ, GIT_AUTHOR_NAME=who[0], GIT_AUTHOR_EMAIL=who[1],
                   GIT_COMMITTER_NAME=who[0], GIT_COMMITTER_EMAIL=who[1])
        subprocess.run(["git", "-C", str(self.root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-q", "-m", "c"], check=True, env=env)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True).strip()

    def sync(self):
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", "HEAD"))

    def merge(self, number):
        branch = self.git("branch", "--show-current")
        self.git("checkout", "-q", "main")
        self.git("-c", "user.name=Train", "-c", "user.email=train@example.test",
                 "merge", "--no-ff", "-m", f"Merge PR #{number} via sandbox-train", branch)
        self.sync()

    def exercise(self, *, pending=False, malformed_pack=False, legacy=False, before_intake=None):
        self.commit(BOT, {"pilot/orchestrator/control.py": "v1\n",
                          "pilot/orchestrator/request_lifecycle_control.json":json.dumps(
                              {"schema_version":"LF_REQUEST_LIFECYCLE_CONTROL_V1","requests":{}}),
                          "pilot/orchestrator/lot_recovery.json":json.dumps(
                              {"schema_version":"LF_LOT_RECOVERY_V1","recoveries":[]}),
                          "pilot/worker_v08/native_format_activation.json":json.dumps(
                              {"schema_version":"LF_NATIVE_FORMAT_ACTIVATION_V1","tasks":{}})})
        source = before_intake(self) if before_intake else None
        self.git("checkout", "-qb", "intake")
        self.commit(BOT, {"pilot/runs/req-101/request.md": "pedido\n",
                          "pilot/runs/req-101/request_meta.json": json.dumps(
                              {"issue":101,"author":"owner","date":"2026-01-01T00:00:00Z"})})
        self.merge(101)
        from pilot.orchestrator.native_lot_registration import canonical
        from pilot.orchestrator.native_lot_binding import map_profile
        from pilot.worker_v08.native_capture_client import task_pack_bytes
        from programming_agent_runner.worker import WORKER_SYSTEM_INSTRUCTION
        path = "apps/time-service/src/main/java/com/lf/X.java"
        lot = {"id":"SOL-1","area":"BACKEND","depends_on":[],
               "write_paths":[path],"profile_code":"PERFIL-PROG-BACKEND-SPRING-EXP"}
        from pilot.orchestrator.intake import canonical as intake_canonical
        package = json.loads((HERE.parents[0]/"runs/sample-reminder-note/analysis.json").read_text())
        package["request_sha256"] = hashlib.sha256(b"pedido\n").hexdigest()
        self.analysis = package
        lots = {"schema_version":"CP33_LOTS_CANDIDATE_V1","production_authority":False,
                "request_id":"req-101","request_sha256":package["request_sha256"],
                "analysis_sha256":hashlib.sha256(intake_canonical(package)).hexdigest(),
                "handoff_allowed":False,"worker_invoked":False,"lots":[lot]}
        self.template_path = "pilot/runs/req-101/templates/t1.task.json"
        exam_path = "pilot/runs/req-101/claude_meta/t1.json"
        if legacy:
            self.template_path = "pilot/orchestrator/native_inputs/t1.task.json"
            exam_path = "pilot/orchestrator/native_inputs/t1.holdout.json"
        context = ".lf/worker-context/t1/"
        template_spec = {"schema_version":1,"task_id":"LF-WORKER-NATIVE-T1",
                         "objective":"Implement visible fixture","base_head_sha":"<FILL_AT_REGISTRATION>",
                         "source_snapshot_sha256":"<FILL_AT_REGISTRATION>","max_attempts":1,
                         "acceptance_commands":[{"name":"visible","argv":["mvn","test"],
                                                 "timeout_seconds":90,"max_output_bytes":4096}],
                         "write_path_patterns":[path],"context_path_patterns":[context+"**"],
                         "protected_path_patterns":["pilot/**"],"allow_deletions":False,
                         "max_patch_bytes":10000,"max_changed_files":1,"max_context_bytes":20000}
        if source is not None:
            # Representative multi-lot plan from the actual pinned PG05
            # candidate. No registration or real request is executed here.
            assert pending
            lots["lots"] = [dict(lot,id=sol["solution_id"],
                                write_paths=[path.replace("X.java",f"X{i}.java")])
                            for i,sol in enumerate(source["pg05_exit"]["solutions"])]
            lots["pg06_source_inputs"] = source
        self.plan = {"schema_version":"CP36_CHAIN_PLAN_V1","request_id":"req-101",
                     "production_authority":False,"lots_sha256":hashlib.sha256(canonical(lots)).hexdigest(),
                     "bindings":[{"lot_id":"SOL-1","task_name":"t1","template_path":self.template_path,
                                  "holdout_metadata_path":exam_path}]}
        if source is not None:
            self.plan["bindings"] = [
                {"lot_id":item["id"],"task_name":f"t{i+1}",
                 "template_path":f"pilot/runs/req-101/templates/t{i+1}.task.json",
                 "holdout_metadata_path":f"pilot/runs/req-101/claude_meta/t{i+1}.json"}
                for i,item in enumerate(lots["lots"])]
        self.lots = lots
        plan_path = ("pilot/orchestrator/chain_plans/req-101.json" if legacy
                     else "pilot/runs/req-101/chain_plan.json")
        self.commit(BOT, {"pilot/runs/req-101/analysis.json": json.dumps(package),
                          "pilot/runs/req-101/state.json":json.dumps({"stage":"LOTS_PLANNED",
                              "request_id":"req-101","lots_sha256":hashlib.sha256(canonical(lots)).hexdigest()}),
                          "pilot/runs/req-101/lots.json": json.dumps(lots),
                          plan_path: json.dumps(self.plan),
                          self.template_path:json.dumps({"task_spec":template_spec})})
        if pending:
            return self
        self.git("checkout", "-qb", "register")
        holdout = {"holdout_sha256":"b"*64,"holdout_ref":"pilot/holdouts/t1.oracle.json.age"}
        self.commit(CLAUDE, {exam_path:json.dumps(holdout),
                             holdout["holdout_ref"]:"fixture-not-a-real-exam"})
        files = {context+name: "fixture "+name for name in ("profile.md","skills.md","protocolo.md")}
        receipt = {"schema_version":"LF_WORKER_PINNED_CONTEXT_RECEIPT_V1",
                   "production_authority":False,"task_name":"t1","area":"BACKEND",
                   "source_lot_paths":[path],"context_sha256":{Path(k).name:hashlib.sha256(v.encode()).hexdigest()
                                                              for k,v in files.items()},
                   "context_paths":sorted([*files,context+"receipt.json"])}
        files[context+"receipt.json"]=json.dumps(receipt)
        self.reg_path = "pilot/worker_v08/native_tasks/t1.json"
        from programming_agent_runner.hashutil import source_snapshot_sha256
        draft_spec = dict(template_spec,base_head_sha=self.git("rev-parse","HEAD"),
                          source_snapshot_sha256=source_snapshot_sha256(self.root))
        draft = {"task_spec":draft_spec,**holdout,"template_path":self.template_path,
                 "template_sha256":hashlib.sha256(canonical(template_spec)).hexdigest()}
        self.commit(BOT, {**files,self.reg_path:json.dumps(draft)})
        base = self.git("rev-parse", "HEAD")
        from programming_agent_runner.hashutil import source_snapshot_sha256
        self.spec = dict(template_spec,base_head_sha=base,source_snapshot_sha256=source_snapshot_sha256(self.root))
        self.pack_path = "pilot/runs/req-101/proposal_requests/t1.task-pack.json"
        self.meta_path = "pilot/runs/req-101/proposal_requests/t1.proposal-request.json"
        self.reg_path = "pilot/worker_v08/native_tasks/t1.json"
        from pilot.worker_v08.export_task_pack import export
        with tempfile.TemporaryDirectory() as temp:
            spec_path=Path(temp)/"spec.json"
            spec_path.write_text(json.dumps(self.spec))
            pack_path=Path(temp)/"pack.json"
            export(self.root,spec_path,pack_path)
            self.pack=pack_path.read_text()
        if malformed_pack:
            self.pack="{}"
        self.meta = {"schema_version":"CP34_NATIVE_PROPOSAL_REQUEST_V1",
                     "task_name":"t1","task_spec_path":self.reg_path,"task_pack_path":self.pack_path,
                     "task_pack_sha256":hashlib.sha256(self.pack.encode()).hexdigest(),"base_head_sha":base,
                     "lot_id":"SOL-1","profile":map_profile(lot["profile_code"],lot["area"]),
                     "production_authority":False,"model_invoked":False,"merge_authorized":False}
        self.registration={"task_spec":self.spec,**holdout,"template_path":self.template_path,
                           "template_sha256":hashlib.sha256(canonical(template_spec)).hexdigest()}
        self.commit(BOT, {self.pack_path:self.pack,self.meta_path:json.dumps(self.meta),
                          self.reg_path:json.dumps(self.registration)})
        self.merge(102)
        return self

    def conditions(self, api=None, archive_reader=None):
        self.sync()
        return load(self.root).exercise_conditions("req-101","HEAD",api=api,archive_reader=archive_reader)


class ExerciseConditions(unittest.TestCase):
    def test_functional_advancement_and_canonical_metadata_enrichment(self):
        from pilot.orchestrator.native_submission_contract import enrich_request
        r = Repo().exercise()
        original = r.conditions()
        self.assertEqual(original["status"],"GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED",original)
        r.commit(BOT, {"apps/x.txt":"new","pilot/runs/req-102/state.json":"{}",
                       r.meta_path:json.dumps(enrich_request(r.meta,r.spec)),
                       "pilot/registry/implemented.json":'{"entries":[]}'})
        later = r.conditions()
        self.assertEqual(later["status"],original["status"],later)
        self.assertEqual(later["exercise_id"],original["exercise_id"])
        self.assertEqual(later["task_seals"],original["task_seals"])
        self.assertFalse(later["autonomy_certified"])

    def test_route_change_and_revert_invalidates(self):
        r = Repo().exercise()
        r.commit(PAULO, {"pilot/orchestrator/control.py":"v2\n"})
        r.commit(PAULO, {"pilot/orchestrator/control.py":"v1\n"})
        result = r.conditions()
        self.assertEqual(result["status"],"INVALIDATED_CONDITION_DRIFT",result)
        self.assertEqual(result["route_sha256"],result["observed_route_sha256"])
        self.assertEqual(len(result["drift"]),2)

    def test_pack_rehash_and_exam_change_detected(self):
        r = Repo().exercise()
        updated = dict(r.meta, task_pack_sha256=hashlib.sha256(b'{"x":1}').hexdigest())
        r.commit(BOT, {r.pack_path:'{"x":1}',r.meta_path:json.dumps(updated),
                       "pilot/holdouts/t1.oracle.json.age":"different-fixture"})
        result = r.conditions()
        self.assertEqual(result["status"],"INVALIDATED_CONDITION_DRIFT",result)
        self.assertEqual(result["task_seals"][0]["task_pack_sha256"],r.meta["task_pack_sha256"])
        self.assertTrue(any(r.pack_path in x["paths"] for x in result["drift"]))

    def test_scoped_policy_changes_only_affect_the_request(self):
        r = Repo().exercise()
        path = "pilot/worker_v08/native_format_activation.json"
        r.commit(BOT, {path:json.dumps({"schema_version":"LF_NATIVE_FORMAT_ACTIVATION_V1",
                                      "tasks":{"other":900}})})
        self.assertEqual(r.conditions()["status"],"GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED")
        r.commit(PAULO, {path:json.dumps({"schema_version":"LF_NATIVE_FORMAT_ACTIVATION_V1",
                                         "tasks":{"other":900,"t1":901}})})
        self.assertEqual(r.conditions()["status"],"INVALIDATED_CONDITION_DRIFT")

    def test_verified_terminal_boundary_excludes_later_maintenance(self):
        from pilot.orchestrator.lifecycle_test_support import evidence_fixture
        from pilot.orchestrator.pg37_evidence import render
        r = Repo().exercise()
        sha = r.git("rev-parse","HEAD")
        record = evidence_fixture("req-101","SOL-1",sha)
        r.commit(BOT, {"pilot/runs/req-101/state.json":json.dumps({"stage":"LOTS_PLANNED","request_id":"req-101"}),
                       "pilot/registry/implemented.json":json.dumps({"entries":[{"request":"req-101","lot":"SOL-1","merge_sha":sha,"status":"ATTESTED"}]}),
                       f"pilot/runs/req-101/evidence/SOL-1-{sha[:12]}.json":json.dumps(record),
                       "pilot/runs/req-101/H_REPORT.md":render("req-101",[record])})
        closed = r.git("rev-parse","HEAD")
        r.commit(PAULO, {"pilot/orchestrator/control.py":"post-close maintenance"})
        result = r.conditions()
        self.assertEqual(result["exercise_end_sha"],closed,result)
        self.assertEqual(result["status"],"GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED",result)

    def test_pending_lot_is_not_a_sealed_task_or_functional_error(self):
        r = Repo().exercise(pending=True)
        result = r.conditions()
        self.assertIn("t1:TASK_NOT_YET_REGISTERED",result["missing"])
        self.assertEqual(result["status"],"CONDITIONS_UNRESOLVED")

    def test_hash_consistent_empty_pack_rejected(self):
        r = Repo().exercise(malformed_pack=True)
        result = r.conditions()
        self.assertIn("t1:TASK_SEAL_INCONSISTENT",result["missing"])
        self.assertFalse(result["task_seals"])

    def test_plan_binding_missing_and_reverted_detected(self):
        r = Repo().exercise()
        name="pilot/runs/req-101/chain_plan.json"
        r.commit(PAULO,{name:json.dumps(dict(r.plan,bindings=[]))})
        r.commit(BOT,{name:json.dumps(r.plan)})
        result=r.conditions()
        self.assertEqual(result["status"],"INVALIDATED_CONDITION_DRIFT",result)
        self.assertTrue(any(name in x["paths"] for x in result["drift"]))

    def test_foreign_legacy_and_own_packet_drift(self):
        r=Repo().exercise()
        foreign="pilot/orchestrator/native_inputs/other.task.json"
        other="pilot/orchestrator/evidence_inputs/req-102/SOL-1.json"
        own="pilot/orchestrator/evidence_inputs/req-101/SOL-1.json"
        r.commit(BOT,{foreign:"{}",other:"{}",own:'{"a":1}'})
        first=r.conditions()
        self.assertEqual(first["status"],"INVALIDATED_CONDITION_DRIFT",first)
        self.assertNotIn(own,first["generated_inputs"])
        self.assertEqual([x["paths"] for x in first["drift"]],[[own]])
        r.commit(PAULO,{foreign:'{"a":2}',other:'{"a":2}',own:'{"a":2}'})
        r.commit(BOT,{own:'{"a":1}'})
        result=r.conditions()
        self.assertEqual(result["status"],"INVALIDATED_CONDITION_DRIFT",result)
        self.assertEqual([x["paths"] for x in result["drift"]],[[own],[own],[own]])
        (r.root/own).unlink()
        r.commit(BOT,{})
        removed=r.conditions()
        self.assertEqual([x["paths"] for x in removed["drift"]],[[own],[own],[own],[own]])

    def test_first_packet_after_task_successor_keeps_original_lot_seal(self):
        r=Repo().exercise(pending=True,legacy=True)
        own="pilot/orchestrator/evidence_inputs/req-101/SOL-1.json"
        recovery={"schema_version":"LF_LOT_RECOVERY_V1","recoveries":[
            {"request_id":"req-101","lot_id":"SOL-1","original_task":"t1","successor_task":"t12",
             "original_run_ids":[1,2,3],"forgiven_run_ids":[],"max_additional_attempts":1,
             "blocked_pr":104,"blocked_pr_head":"a"*40}]}
        r.commit(BOT,{"pilot/orchestrator/lot_recovery.json":json.dumps(recovery)})
        r.commit(BOT,{own:"{}","pilot/orchestrator/evidence_inputs/req-102/SOL-1.json":"{}"})
        added=r.git("rev-parse","HEAD")
        (r.root/own).unlink()
        r.commit(BOT,{})
        result=r.conditions()
        self.assertEqual(result["status"],"INVALIDATED_CONDITION_DRIFT")
        self.assertNotIn(own,result["generated_inputs"])
        self.assertIn("t12:TASK_NOT_YET_REGISTERED",result["missing"])
        self.assertEqual([row["commit"] for row in result["drift"] if own in row["paths"]],
                         [added,r.git("rev-parse","HEAD")])

    def test_packet_before_verified_replan_uses_new_lot_lifetime(self):
        from pilot.orchestrator.pg06_baseline import REPO, _seal
        r=Repo().exercise(pending=True)
        folder="pilot/runs/req-101/"
        plan_path=folder+"chain_plan.json"
        initial=r.git("rev-parse","HEAD")
        files={path:r.git("show",initial+":"+path) for path in
               (plan_path,folder+"analysis.json",folder+"lots.json",folder+"state.json",r.template_path)}
        # Build two actual synthetic Train merges around an owner-approved
        # retirement. No Worker run, proposal, or external write is involved.
        intake=r.git("rev-parse",initial+"^")
        r.git("reset","--hard",intake)
        responses={}
        def merged(number,branch,when):
            r.merge(number)
            sha=r.git("rev-parse","HEAD")
            parents=r.git("show","-s","--format=%P",sha).split()
            responses[f"pulls/{number}"]={"number":number,"merged":True,"merge_commit_sha":sha,
                "merged_at":when,"base":{"ref":"main","repo":{"full_name":REPO}},
                "head":{"ref":branch,"sha":parents[1],"repo":{"full_name":REPO}}}
            responses["commits/"+sha]={"sha":sha,"parents":[{"sha":p} for p in parents],
                "commit":{"message":f"Merge PR #{number} via sandbox-train"}}
            return sha
        branch="lf/generated-t7/"+intake[:12]+"-req-101"
        r.git("checkout","-qb",branch)
        r.commit(BOT,files)
        merged(111,branch,"2026-01-01T01:00:00Z")
        r.git("checkout","-qb","retire")
        (r.root/plan_path).unlink()
        r.commit(BOT,{})
        merged(112,"lf/retire/req-101","2026-01-01T02:00:00Z")
        own="pilot/orchestrator/evidence_inputs/req-101/SOL-1.json"
        r.commit(BOT,{own:"{}"})
        introduced=r.git("rev-parse","HEAD")
        branch="lf/generated-t7/"+introduced[:12]+"-req-101"
        r.git("checkout","-qb",branch)
        r.commit(BOT,{plan_path:files[plan_path]})
        seal=merged(113,branch,"2026-01-01T03:00:00Z")
        responses["issues/112/events?per_page=100&page=1"]=[{"id":1,"event":"labeled",
            "actor":{"login":"paulozterra"},"label":{"name":"ready-to-merge"},
            "created_at":"2026-01-01T01:55:00Z"}]
        def api(path):
            if path in responses:return responses[path]
            if path.startswith("actions/workflows/") and "/runs?created=" in path:
                return {"total_count":0,"workflow_runs":[]}
            if path.startswith("pulls?state=all&sort=created&direction=desc"):
                return []
            raise KeyError(path)
        self.assertEqual(_seal(r.root,"req-101",seal,api)[0],seal)
        governed=r.conditions(api)
        self.assertEqual(governed["generated_inputs"][own]["commit"],introduced)
        self.assertFalse(any(own in row["paths"] for row in governed["drift"]))
        unresolved=r.conditions(lambda path: [] if path.startswith("issues/112/events?") else api(path))
        self.assertNotIn(own,unresolved["generated_inputs"])
        self.assertIn("F1C_PLAN_RETIREMENT_PROVENANCE_UNRESOLVED",unresolved["missing"])
        self.assertTrue(any(own in row["paths"] for row in unresolved["drift"]))
        (r.root/own).unlink()
        r.commit(BOT,{})
        self.assertTrue(any(own in row["paths"] for row in r.conditions(api)["drift"]))

    def test_legacy_owned_template_drift_and_pending_successor(self):
        r=Repo().exercise(pending=True,legacy=True)
        initial=r.conditions()
        self.assertIn("t1:TASK_NOT_YET_REGISTERED",initial["missing"])
        policy={"schema_version":"LF_LOT_RECOVERY_V1","recoveries":[
            {"request_id":"req-101","lot_id":"SOL-1","original_task":"t1","successor_task":"t12",
             "original_run_ids":[1,2,3],"forgiven_run_ids":[],"max_additional_attempts":1,
             "blocked_pr":104,"blocked_pr_head":"a"*40}]}
        r.commit(BOT,{"pilot/orchestrator/lot_recovery.json":json.dumps(policy),
                      "pilot/orchestrator/native_inputs/foreign.task.json":"{}"})
        updated=r.conditions()
        self.assertEqual(updated["exercise_id"],initial["exercise_id"])
        self.assertIn("t12:TASK_NOT_YET_REGISTERED",updated["missing"])
        self.assertEqual(updated["status"],"INVALIDATED_CONDITION_DRIFT")
        original=(r.root/r.template_path).read_text()
        r.commit(PAULO,{r.template_path:'{}',
                        "pilot/orchestrator/native_inputs/foreign.task.json":"changed"})
        r.commit(BOT,{r.template_path:original})
        result=r.conditions()
        self.assertEqual(sum(r.template_path in x["paths"] for x in result["drift"]),2)
        self.assertFalse(any("foreign.task.json" in path for x in result["drift"] for path in x["paths"]))

    def test_terminal_authority_readback_and_missing_or_false_authority(self):
        from pilot.orchestrator.request_lifecycle import transition_marker
        from pilot.orchestrator.pg37_evidence import render
        r=Repo().exercise()
        folder="pilot/runs/req-101/"
        report=render("req-101",[])
        r.commit(BOT,{"pilot/registry/implemented.json":'{"entries":[]}',
                      folder+"H_REPORT.md":report})
        base=r.git("rev-parse","HEAD")
        old=json.loads((r.root/(folder+"state.json")).read_text())
        state=dict(old,stage="CANCELLED_FINAL",production_authority=False,handoff_allowed=False,
                   downstream_authorized=False,terminal={"schema_version":"LF_REQUEST_TERMINAL_V1",
                    "base_sha":base,"authorization_pr":103,"completed_merge_shas":{},
                    "report_sha256":hashlib.sha256(report.encode()).hexdigest(),"exhaustion":{}})
        r.git("checkout","-qb","terminal")
        r.commit(PAULO,{folder+"state.json":json.dumps(state)})
        head=r.git("rev-parse","HEAD")
        r.merge(103)
        merged=r.git("rev-parse","HEAD")
        r.commit(PAULO,{"pilot/orchestrator/control.py":"post-terminal maintenance"})
        tip=r.git("rev-parse","HEAD")
        repo="paulozterra/lf-programming-sandbox"
        def api(path):
            if path=="pulls/103":
                return {"number":103,"merged":True,"merge_commit_sha":merged,"merged_at":"2026-01-02T00:00:00Z",
                        "base":{"ref":"main","repo":{"full_name":repo}},
                        "head":{"ref":"lf/chain-terminal/req-101-"+base[:12],"sha":head,"repo":{"full_name":repo}}}
            if path=="commits/"+merged:
                return {"sha":merged,"parents":[{"sha":base},{"sha":head}],
                        "commit":{"message":"Merge PR #103 via sandbox-train"}}
            if path=="compare/"+merged+"..."+tip:
                return {"behind_by":0,"merge_base_commit":{"sha":merged}}
            if path=="issues/103/events?per_page=100&page=1":
                return [{"id":1,"event":"labeled","actor":{"login":"paulozterra"},
                         "label":{"name":"ready-to-merge"},"created_at":"2026-01-01T23:55:00Z"}]
            if path=="pulls/103/reviews?per_page=100&page=1":
                return [{"id":2,"state":"COMMENTED","user":{"login":"paulozterra"},"commit_id":head,
                         "body":transition_marker("req-101","LOTS_PLANNED","CANCELLED_FINAL",head),
                         "submitted_at":"2026-01-01T23:56:00Z"}]
            raise AssertionError(path)
        valid=r.conditions(api)
        from unittest.mock import patch
        from pilot.orchestrator import request_lifecycle as life
        with patch.dict(os.environ,{"GH_TOKEN":"offline-read-only","GITHUB_REPOSITORY":repo}), \
                patch.object(life,"github_issue_api",api):
            operational=r.conditions()
        self.assertEqual(operational["exercise_end_sha"],merged,operational)
        self.assertEqual(valid["exercise_end_sha"],merged,valid)
        self.assertEqual(valid["status"],"GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED",valid)
        def false_api(path):
            if "/reviews?" in path:
                return []
            return api(path)
        for transport in (None,false_api):
            invalid=r.conditions(transport)
            self.assertEqual(invalid["exercise_end_sha"],tip,invalid)
            self.assertIn("F1C_TERMINAL_AUTHORITY_UNRESOLVED",invalid["missing"])
            self.assertEqual(invalid["status"],"INVALIDATED_CONDITION_DRIFT")

    def test_pg06_packet_to_cp37_to_t0_keeps_unverified_status(self):
        import sys
        from unittest.mock import patch
        from pilot.orchestrator.pg37_evidence import generate, render, run_stage
        sys.path.insert(0,str(HERE.parents[0]/"lf_producers_pinned/pg06_preflight_candidate/tests"))
        import test_pg06_c1_c5_chain_v1 as pg06
        import test_pg05_chain_c1_c5_v1 as pg05
        for variant in ("historical","late","missing","wrong_base"):
            with self.subTest(variant=variant):
                r=Repo().exercise()
                base=r.conditions()["baseline_head_sha"]
                target=base if variant!="wrong_base" else "a"*40
                def exit_():
                    inputs=pg05.exit_fixture()
                    inputs["target_binding"]={"repo_full_name":"paulozterra/lf-programming-sandbox",
                                              "base_head_sha":target,"target_binding_ref":"fixture://analysis-target-binding"}
                    return pg05.assemble_pg04_exit_candidate(**inputs)
                original=pg05.manifest
                def manifest(*args):
                    value=original(*args)
                    value["source_head_sha"]=target
                    return value
                with patch.object(pg05,"pg04_real_exit",exit_),patch.object(pg05,"manifest",manifest),patch.object(pg06,"BASE",target):
                    x=pg06.make_chain()
                full={"pg05_exit":x["exit"],"pg01_currentness_binding":x["currentness"],
                      "toolchain_catalog":x["catalog"],"environment_observations":x["env"],
                      "a7_material_front_coverage":x["a7"],"solution_reversibility_plans":x["plans"],
                      "baseline_observations":x["baseline"]}
                lot=r.lots["lots"][0]
                path=lot["write_paths"][0]
                packet={"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":lot["id"],
                        "requirement_links":[],"producer_inputs":{"PG-06":full}}
                packet_path="pilot/orchestrator/evidence_inputs/req-101/SOL-1.json"
                if variant in ("historical","wrong_base"):
                    r.commit(BOT,{packet_path:json.dumps(packet)})
                r.commit(BOT,{path:"fixture functional change"})
                merge=r.git("rev-parse","HEAD")
                if variant=="late":
                    r.commit(BOT,{packet_path:json.dumps(packet)})
                def stage(name,p):
                    if name=="PG-06":
                        return run_stage(name,p)
                    raise ValueError("SYNTHETIC_NOT_EXECUTED")
                report=generate(r.root,"req-101",lot,merge,{path},packet,r.analysis,
                                build_runner=lambda *args: [],stage_runner=stage)
                self.assertEqual(report["stages"]["PG-06"]["evidence"]["baseline_candidate"],x["c4"])
                folder="pilot/runs/req-101/"
                r.commit(BOT,{"pilot/registry/implemented.json":json.dumps({"entries":[
                              {"request":"req-101","lot":"SOL-1","merge_sha":merge,"status":"ATTESTED"}]}),
                              folder+"H_REPORT.md":render("req-101",[report]),
                              folder+"evidence/SOL-1-"+merge[:12]+".json":json.dumps(report)})
                result=r.conditions()
                self.assertEqual(result["pg06_baseline_status"],"BASELINE_EXECUTION_NOT_ATTESTED",result)
                # None of these caller-provided packets has an authenticated
                # preseal plan source; even the former historical case is late.
                self.assertFalse(result["pg06_candidates"],result)
                self.assertTrue(any("F1C_PG06_" in e for e in result["missing"]),result)

    def test_t9_prepare_job_has_read_only_permissions(self):
        import yaml
        workflow=yaml.safe_load((HERE.parents[1]/".github/workflows/request-finalize.yml").read_text())
        prepare=workflow["jobs"]["prepare"]
        self.assertEqual(prepare["permissions"],{"contents":"read","pull-requests":"read",
                                                "issues":"read","actions":"read"})
        step=next(s for s in prepare["steps"] if s.get("name")=="Generate reports for terminal request states only")
        self.assertIn("--prepare-terminal-reports",step["run"])
        self.assertEqual(step["env"]["GH_TOKEN"],"${{ github.token }}")
        close=workflow["jobs"]["finalize"]
        self.assertEqual(close["needs"],"prepare")
        self.assertTrue(any(s.get("with",{}).get("name")=="t9-intervention-reports" for s in close["steps"]))
        self.assertNotIn("permissions",workflow)

    def test_invalid_intake_is_unresolved(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/req-101/request.md":"manual"})
        result = r.conditions()
        self.assertEqual(result["status"],"UNRESOLVED")
        self.assertFalse(result["autonomy_certified"])



class InterventionReport(unittest.TestCase):
    def run_report(self, repo):
        mod = load(repo.root)
        return mod.report("demo", "HEAD", with_labels=False)

    def test_fully_automatic_request_reports_no(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n"})
        r.commit(BOT, {"pilot/runs/demo/analysis.json": "{}", "pilot/runs/demo/lots.json":
                       json.dumps({"lots": [{"write_paths": ["apps/x/src/main/A.java"]}]}),
                       "pilot/runs/demo/templates/t1.task.json": "{}"})
        r.commit(CLAUDE, {"pilot/runs/demo/claude_meta/t1.json": "{}",
                          "pilot/holdouts/t1.oracle.json.age": "x"})
        r.commit(BOT, {"pilot/worker_v08/native_tasks/t1.json": "{}", "apps/x/src/main/A.java": "class A{}"})
        rep = self.run_report(r)
        self.assertEqual(rep["intervencion_manual"], "UNKNOWN", rep["by_code"])
        self.assertIsNone(rep["intervention_count"])
        self.assertEqual(rep["observed_intervention_count"], 0)

    def test_manual_division_contract_base_and_registration_reported(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n",
                         "pilot/runs/demo/planning_fixture.json": "{}"})
        r.commit(CLAUDE, {"apps/x/API_SPEC.md": "x", "apps/x/pom.xml": "<p/>",
                          "pilot/runs/demo/templates/t1.task.json": "{}",
                          "pilot/runs/demo/claude_meta/t1.json": "{}"})
        r.commit(CLAUDE, {"pilot/worker_v08/native_tasks/t1.json": "{}",
                          "apps/x/src/test/T.java": "class T{}"})
        rep = self.run_report(r)
        self.assertEqual(rep["intervencion_manual"], "SI")
        for code in ("MANUAL_LOT_DIVISION", "MANUAL_CONTRACT", "MANUAL_BASE_PREP",
                     "MANUAL_TASK_TEMPLATE", "MANUAL_REGISTRATION", "MANUAL_TEST_EDIT"):
            self.assertIn(code, rep["by_code"])

    def test_bot_registration_publishes_pack_without_manual_intervention(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\\n"})
        r.commit(BOT, {
            "pilot/runs/demo/proposal_requests/t1.task-pack.json": '{"version":1}',
            "pilot/runs/demo/proposal_requests/t1.proposal-request.json": '{"task_name":"t1"}',
            "pilot/worker_v08/native_tasks/t1.json": "{}",
        })
        rep = self.run_report(r)
        self.assertEqual(rep["intervencion_manual"], "UNKNOWN", rep["by_code"])
        self.assertIsNone(rep["intervention_count"])
        self.assertEqual(rep["observed_intervention_count"], 0)
        pack_rows = [row for row in rep["rows"] if
                     "/proposal_requests/" in row["path"]]
        self.assertEqual(len(pack_rows), 2)
        self.assertTrue(all(row["actor"] == "BOT" and
                            row["verdict"] == "AUTOMATIC" for row in pack_rows))

    def test_person_publishing_pack_remains_manual_registration(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\\n"})
        r.commit(PAULO, {
            "pilot/runs/demo/proposal_requests/t1.task-pack.json": "{}",
            "pilot/runs/demo/proposal_requests/t1.proposal-request.json": "{}",
        })
        rep = self.run_report(r)
        self.assertIn("MANUAL_REGISTRATION", rep["by_code"])
        self.assertEqual(rep["intervencion_manual"], "SI")

    def test_history_before_request_is_ignored(self):
        r = Repo()
        r.commit(PAULO, {"apps/x/src/main/A.java": "old"})
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n"})
        r.commit(BOT, {"pilot/runs/demo/lots.json":
                       json.dumps({"lots": [{"write_paths": ["apps/x/src/main/A.java"]}]}),
                       "apps/x/src/main/A.java": "new"})
        self.assertEqual(self.run_report(r)["intervencion_manual"], "UNKNOWN")

    def test_manual_code_on_write_path_is_intervention(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n"})
        r.commit(BOT, {"pilot/runs/demo/lots.json":
                       json.dumps({"lots": [{"write_paths": ["apps/x/src/main/A.java"]}]})})
        r.commit(PAULO, {"apps/x/src/main/A.java": "hand written"})
        self.assertIn("MANUAL_CODE", self.run_report(r)["by_code"])


    def test_foreign_ledger_only_is_not_a_request_intervention(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n"})
        r.commit(PAULO, {"pilot/registry/implemented.json": json.dumps(
            {"entries": [{"request": "other", "lot": "X"}]})})
        rep = self.run_report(r)
        self.assertEqual(rep["by_code"], {})
        self.assertEqual(rep["intervencion_manual"], "UNKNOWN")

    def test_manual_event_pages_ready_and_cutoff(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        first = [{"id": n, "event": "commented"} for n in range(1, 101)]
        def event(n, action, actor, day=1):
            return {"id": n, "event": action, "label": {"name": "ready-to-merge"},
                    "actor": actor, "created_at": f"2026-01-0{day}T12:00:00Z"}
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        human = {"login": "owner", "type": "User"}
        second = [event(101, "labeled", bot), event(102, "ready_for_review", human),
                  event(103, "labeled", human), event(104, "labeled", human, 3),
                  event(105, "convert_to_draft", {})]
        api = lambda path: first if path.endswith("page=1") else second
        events = mod.label_events([{"number": 5}], api=api, start=start, end=end)
        self.assertEqual([x["event_id"] for x in events], [101, 102, 103, 105])
        self.assertEqual([x["verdict"] for x in events],
                         ["AUTOMATIC", "INTERVENTION", "INTERVENTION", "UNKNOWN"])
        self.assertEqual(events[1]["category"], "GOVERNANCE")
        self.assertEqual(events[2]["code"], "MANUAL_LABEL")

    def test_platform_error_is_not_zero(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        def unavailable(_path):
            raise OSError("unavailable")
        events = mod.label_events([{"number": 9}], api=unavailable,
                                  start=datetime(2026, 1, 1, tzinfo=timezone.utc),
                                  end=datetime(2026, 1, 2, tzinfo=timezone.utc))
        self.assertEqual(events, [{"pr": 9, "verdict": "UNKNOWN", "code": "LABEL_EVENTS_UNAVAILABLE"}])

    def test_report_keeps_manual_findings_when_platform_unavailable(self):
        r = Repo()
        r.commit(PAULO, {"pilot/runs/demo/request.md": "pedido\n",
                         "pilot/runs/demo/planning_fixture.json": "{}"})
        rep = self.run_report(r)
        self.assertEqual(rep["intervencion_manual"], "SI")
        self.assertGreater(rep["observed_intervention_count"], 0)
        self.assertIsNone(rep["intervention_count"])
        self.assertIsNone(rep["costs"]["exercise_total_usd"])
        self.assertIsNone(rep["costs"]["native_incremental_api_usd"])
        self.assertEqual(rep["terminal"]["stage"], "UNATTESTED")


    def test_terminal_projection_retains_partial_lots_and_missing_evidence(self):
        from unittest.mock import patch
        from pilot.orchestrator import request_finalize as final
        r = Repo()
        mod = load(r.root)
        rev = r.git("rev-parse", "HEAD")
        merge = "a" * 40
        with patch.object(final, "lot_registry", return_value=(["A", "B"], {"A": merge})), \
                patch.object(final, "read_state", return_value={"stage": "LOTS_PLANNED"}), \
                patch.object(final.MainView, "read", return_value=json.dumps({"entries": [
                    {"request": "req-101", "lot": "A", "status": "ATTESTED"}]}).encode()), \
                patch.object(final, "evidence_records", side_effect=ValueError("missing")), \
                patch.object(final, "terminal_outcome", return_value=None):
            result = mod.terminal_projection("req-101", rev, {}, None)
        self.assertEqual(result["stage"], "NONTERMINAL_OBSERVED")
        self.assertEqual((result["planned_count"], result["integrated_count"]), (2, 1))
        self.assertEqual(result["lots"][0]["cp37"], "UNATTESTED")
        self.assertEqual(result["lots"][1]["implementation"], "NOT_INTEGRATED")
        self.assertIn("CP37_EVIDENCE_UNRESOLVED:A", result["missing"])
        self.assertEqual(result["times"], {})

    def test_actions_rerun_actor_is_attempt_specific_and_cutoff_bounded(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        repo = {"full_name": "paulozterra/lf-programming-sandbox", "id": 1}
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        human = {"login": "owner", "type": "User"}
        run = {"id": 77, "run_attempt": 3, "display_title": "sandbox-train PR #5",
               "head_sha": "a"*40, "head_branch": "main", "repository": repo,
               "head_repository": repo, "path": ".github/workflows/sandbox-train.yml"}
        def api(path):
            if path.startswith("actions/workflows/"):
                rows = [run] if "sandbox-train.yml" in path else []
                return {"total_count": len(rows), "workflow_runs": rows}
            n = int(path.rsplit("/", 1)[1])
            return dict(run, run_attempt=n, actor=bot, triggering_actor=human,
                        event="workflow_dispatch", status="completed", conclusion="failure",
                        run_started_at="2026-01-01T12:00:00Z" if n < 3 else "2026-01-03T00:00:00Z")
        rows, missing = mod.actions_history("req-101", {"tasks": [], "commits": []},
            [{"number": 5, "branch": "lf/request/req-101", "head": "a"*40}],
            {}, api, None, start, end)
        self.assertEqual(missing, [])
        self.assertEqual([x["run_attempt"] for x in rows], [1, 2])
        self.assertEqual(rows[0]["verdict"], "OBSERVED")
        self.assertEqual(rows[1]["code"], "MANUAL_RERUN")
        self.assertEqual(rows[1]["actor"], "owner")

    def test_native_cost_inventory_failure_never_becomes_zero(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        def api(_):
            raise OSError("unavailable")
        row = mod._native_artifacts({"id": 3, "run_attempt": 1}, "t1", {},
                                    api, lambda _: b"", datetime.now(timezone.utc))
        self.assertIsNone(row["incremental_api_usd"])
        self.assertEqual(row["attempt_evidence"], "UNATTESTED")
        self.assertIn("missing", row)

    def test_native_cost_receipt_is_bounded_and_pack_bound(self):
        import io
        import zipfile
        from datetime import datetime, timezone
        mod = load(Repo().root)
        sha, pack = "a"*40, "b"*64
        run = {"id": 77, "run_attempt": 1, "head_sha": sha, "head_branch": "main",
               "event": "workflow_dispatch", "display_title": "lf-native-t1-a1",
               "created_at": "2026-01-01T00:00:00Z", "repository": {"id": 1}}
        cost = {"schema_version": "LF_NATIVE_INCREMENTAL_API_COST_V1",
                "cost_scope": "incremental_api", "real_api_usage": False, "api_calls": 0,
                "total_usd": 0, "subscription_cost": "NOT_EVALUATED", "tokens": "NOT_REPORTED"}
        status = {"schema_version": "LF_NATIVE_RESULT_SUMMARY_V1", "task_id": "t1",
                  "attempt": 1, "task_pack_sha256": pack, "production_authority": False,
                  "receipt_authenticated": False}
        proof = {"task_id": "t1", "attempt": 1, "task_pack_sha256": pack, "run_id": 77}
        def archive(values):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                for name, value in values.items():
                    z.writestr(name, json.dumps(value))
            return data.getvalue()
        blobs = {1: archive({"attempt-proof.json": proof}),
                 2: archive({"status.json": status, "feedback.json": {}, "cost.json": cost})}
        def api(_):
            rows = [{"id": n, "name": name, "expired": False,
                     "created_at": "2026-01-01T01:00:00Z",
                     "digest": "sha256:" + hashlib.sha256(blobs[n]).hexdigest(),
                     "workflow_run": {"id": 77, "head_sha": sha, "repository_id": 1,
                                      "head_repository_id": 1, "head_branch": "main"}}
                    for n, name in ((1, "native-attempt-proof"), (2, "native-visible-feedback-and-cost"))]
            return {"total_count": 2, "artifacts": rows}
        end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        reader = lambda path: blobs[int(path.split("/")[2])]
        row = mod._native_artifacts(run, "t1", {"task_pack_sha256": pack}, api, reader, end)
        self.assertEqual(row["incremental_api_usd"], 0, row)
        self.assertEqual(row["attempt_evidence"], "PROOF_OBSERVED_NOT_EFFECTIVE_BUDGET")
        wrong = mod._native_artifacts(run, "t1", {"task_pack_sha256": "c"*64}, api, reader, end)
        self.assertIsNone(wrong["incremental_api_usd"])
        tampered = mod._native_artifacts(run, "t1", {"task_pack_sha256": pack}, api,
            lambda path: reader(path) + b"x", end)
        self.assertIsNone(tampered["incremental_api_usd"])

if __name__ == "__main__":
    unittest.main()
