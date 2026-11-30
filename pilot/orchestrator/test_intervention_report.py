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
        self.assertEqual(result["historical_tasks"][0]["task_id"], "t1")
        self.assertEqual(result["historical_tasks"][0]["pack_status"], "TASK_NOT_YET_REGISTERED")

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
        self.assertEqual(len(governed["plan_lifetimes"]), 2)
        old, current = governed["plan_lifetimes"]
        self.assertEqual(old["status"], "RETIRED_VERIFIED")
        self.assertEqual(old["retirement"]["pr"], 112)
        self.assertEqual(old["successor_plan_sha"], seal)
        self.assertEqual(current["status"], "CURRENT_OBSERVED")
        self.assertEqual(old["lot_ids"], current["lot_ids"])
        self.assertEqual(governed["generated_inputs"][own]["commit"],introduced)
        self.assertFalse(any(own in row["paths"] for row in governed["drift"]))
        unresolved=r.conditions(lambda path: [] if path.startswith("issues/112/events?") else api(path))
        self.assertNotIn(own,unresolved["generated_inputs"])
        self.assertIn("F1C_PLAN_RETIREMENT_PROVENANCE_UNRESOLVED",unresolved["missing"])
        self.assertEqual(unresolved["plan_lifetimes"][0]["status"], "RETIREMENT_UNRESOLVED")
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
        identities = {x["task_id"]: x for x in updated["historical_tasks"]}
        self.assertEqual(identities["t1"]["identity_role"], "SUPERSEDED")
        self.assertEqual(identities["t12"]["identity_role"], "SUCCESSOR")
        self.assertEqual(identities["t12"]["original_task_id"], "t1")
        self.assertEqual(identities["t12"]["pack_status"], "TASK_NOT_YET_REGISTERED")
        self.assertEqual(updated["recovery_history"][-1]["records"][0]["original_run_ids"], [1, 2, 3])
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
        # Preserve the positive causal case: this commit also changes its own request evidence.
        r.commit(PAULO, {"apps/x/src/main/A.java": "hand written",
                         "pilot/runs/demo/state.json": "{}"})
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
               "event": "workflow_dispatch", "created_at": "2026-01-01T11:55:00Z",
               "pull_requests": [{"number": 5}],
               "head_repository": repo, "path": ".github/workflows/sandbox-train.yml"}
        def api(path):
            if path.startswith("actions/workflows/"):
                rows = [run] if "sandbox-train.yml" in path else []
                return {"total_count": len(rows), "workflow_runs": rows}
            if "/jobs?" in path:
                n = int(path.split("/attempts/")[1].split("/")[0])
                return {"total_count": 1, "jobs": [{"id": n, "run_id": 77, "run_attempt": n,
                    "started_at": "2026-01-01T12:01:00Z", "completed_at": "2026-01-01T12:11:00Z"}]}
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
        self.assertEqual(rows[1]["actor_kind"], "PLATFORM_USER")
        self.assertFalse(rows[1]["human_verified"])
        self.assertIsNone(rows[1]["wait_interval"])
        intervals = [(i["start"], i["end"]) for row in rows for i in row["execution_intervals"]]
        self.assertEqual(mod._union_seconds(intervals), 600)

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
        from programming_agent_runner.hashutil import canonical_json_bytes
        from pilot.orchestrator.pg06_baseline import REPO
        r = Repo().exercise()
        mod = load(r.root)
        sha = r.git("rev-parse", "HEAD")
        seal = dict(r.conditions()["task_seals"][0], request_id="req-101", history_end_sha=sha)
        pack = seal["task_pack_sha256"]
        proposal_commit, proposal_hash = "a"*40, "c"*64
        run = {"id": 77, "run_attempt": 1, "head_sha": sha, "head_branch": "main",
               "event": "workflow_dispatch", "display_title": "lf-native-t1-a1-" + proposal_commit,
               "created_at": "2026-01-01T02:00:00Z", "run_started_at": "2026-01-01T02:01:00Z",
               "status": "completed", "conclusion": "success",
               "repository": {"id": 1, "full_name": REPO}, "head_repository": {"id": 1, "full_name": REPO},
               "path": ".github/workflows/worker-native.yml"}
        cost = {"schema_version": "LF_NATIVE_INCREMENTAL_API_COST_V1",
                "cost_scope": "incremental_api", "real_api_usage": False, "api_calls": 0,
                "total_usd": 0, "subscription_cost": "NOT_EVALUATED", "tokens": "NOT_REPORTED"}
        feedback = {"schema_version": "LF_NATIVE_VISIBLE_FEEDBACK_V1", "attempt": 1,
                    "kind": "VISIBLE_ACCEPTANCE_ONLY", "commands": [
                        {"name": "visible", "status": "PASS", "reason": None, "returncode": 0,
                         "stdout_excerpt": "", "stderr_excerpt": ""}]}
        status = {"schema_version": "LF_NATIVE_RESULT_SUMMARY_V1", "task_id": "t1",
                  "attempt": 1, "task_pack_sha256": pack, "production_authority": False,
                  "receipt_authenticated": False, "authority": "REAL_SANDBOX_UNAUTHENTICATED",
                  "status": "PASS", "proposal_sha256": proposal_hash,
                  "feedback_sha256": hashlib.sha256(canonical_json_bytes(feedback)).hexdigest()}
        proof = {"task_id": "t1", "attempt": 1, "task_pack_sha256": pack, "run_id": 77}
        fmt = {"schema_version": "LF_NATIVE_FORMAT_RESULT_V2", "task_id": "t1",
               "proposal_commit_sha": proposal_commit, "run_id": 77, "next_functional_attempt": 1,
               "functional_attempt_consumed": False, "task_pack_sha256": pack,
               "proposal_sha256": proposal_hash, "patch_sha256": "d"*64,
               "status": "PASS", "reason": "OK", "paths": [], "diagnostics": []}
        def step(name, minute, conclusion="success"):
            stamp = f"2026-01-01T02:{minute:02d}:00Z"
            return {"name": name, "conclusion": conclusion, "started_at": stamp, "completed_at": stamp}
        worker = step("Execute original run_verified_worker using native proposal (single attempt)", 9)
        job = {"id": 501, "name": "native", "run_id": 77, "run_attempt": 1,
               "status": "completed", "conclusion": "success",
               "started_at": "2026-01-01T02:02:00Z", "completed_at": "2026-01-01T02:20:00Z",
               "steps": [step("Independently attest source workflow and exact proposal-only commit", 3),
                         step("Prevalidate native proposal format before examiner material", 4),
                         step("Upload public native format preflight evidence", 5), worker,
                         step("Upload CI-generated attempt proof for future run admission", 10),
                         step("Upload CI-generated signed NO_ATTEMPT marker for forgivable pre-attempt refusal", 11),
                         step("Upload cost and visible-only feedback", 12)]}
        def archive(values):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                for name, value in values.items():
                    z.writestr(name, json.dumps(value))
            return data.getvalue()
        def rebuild():
            return {1: archive({"attempt-proof.json": proof}),
                    2: archive({"status.json": status, "feedback.json": feedback, "cost.json": cost}),
                    3: archive({"format-result.json": fmt})}
        blobs = rebuild()
        names = {1: ("native-attempt-proof", 10), 2: ("native-visible-feedback-and-cost", 12),
                 3: ("native-format-preflight", 5)}
        expired = set()
        duplicate = False
        publication_parents = r.git("show", "-s", "--format=%P", seal["sealed_at"]).split()
        def api(path):
            if path == "pulls/102":
                return {"number": 102, "merged": True, "merge_commit_sha": seal["sealed_at"],
                        "merged_at": "2026-01-01T01:00:00Z",
                        "base": {"ref": "main", "repo": {"full_name": REPO}},
                        "head": {"sha": publication_parents[1], "repo": {"full_name": REPO}}}
            rows = [{"id": n, "name": name, "expired": n in expired,
                     "created_at": f"2026-01-01T02:{minute:02d}:00Z",
                     "digest": "sha256:" + hashlib.sha256(blobs[n]).hexdigest(),
                     "workflow_run": {"id": 77, "head_sha": sha, "repository_id": 1,
                                      "head_repository_id": 1, "head_branch": "main"}}
                    for n, (name, minute) in names.items()]
            if duplicate:
                rows.append(dict(rows[0], id=99))
            return {"total_count": len(rows), "artifacts": rows}
        end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        reader = lambda path: blobs[int(path.split("/")[2])]
        def result(*, run_override=None, seal_override=None, read=reader):
            return mod._native_artifacts(run if run_override is None else run_override, "t1",
                seal if seal_override is None else seal_override, api, read, end, jobs=[job])
        row = result()
        self.assertEqual(row["incremental_api_usd"], 0, row)
        self.assertEqual(row["attempt_evidence"], "PROOF_OBSERVED_NOT_EFFECTIVE_BUDGET")
        self.assertEqual(row["proposal_hash_corroboration"], "FORMAT_RECEIPT_MATCH")
        self.assertEqual(row["public_result"], "PASS")
        # A valid upload window alone is insufficient: the producer must
        # precede it, with timestamps from this exact attempt.
        def assert_unknown(reason):
            rejected = result()
            self.assertIsNone(rejected["incremental_api_usd"], rejected)
            self.assertEqual(rejected["missing"], reason, rejected)
        def stamp(minute):
            return f"2026-01-01T02:{minute:02d}:00Z"
        def move(step_row, minute):
            step_row.update(started_at=stamp(minute), completed_at=stamp(minute))
        move(worker, 15)
        assert_unknown("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")
        move(worker, 9)
        # Proof still succeeds, but the cost bundle is uploaded too early.
        bundle_step = job["steps"][-1]
        move(bundle_step, 8)
        names[2] = ("native-visible-feedback-and-cost", 8)
        assert_unknown("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")
        move(bundle_step, 12)
        names[2] = ("native-visible-feedback-and-cost", 12)
        format_step = job["steps"][1]
        move(format_step, 6)
        assert_unknown("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")
        move(format_step, 4)
        for field in ("started_at", "completed_at"):
            value = worker.pop(field)
            assert_unknown("ARTIFACT_PRODUCER_TIME_UNRESOLVED")
            worker[field] = value
        value = format_step.pop("completed_at")
        assert_unknown("ARTIFACT_PRODUCER_TIME_UNRESOLVED")
        format_step["completed_at"] = value
        source = job["steps"][0]
        value = source.pop("completed_at")
        assert_unknown("ARTIFACT_SOURCE_TIME_UNRESOLVED")
        source["completed_at"] = value
        move(source, 10)
        assert_unknown("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")
        move(source, 3)
        # Platform timestamps may be equal to the second.
        move(worker, 10)
        self.assertEqual(result()["incremental_api_usd"], 0)
        move(worker, 9)
        value = bundle_step.pop("started_at")
        assert_unknown("ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
        bundle_step["started_at"] = value
        # Authentic FAIL is also zero incremental API usage, not a success.
        run["conclusion"] = job["conclusion"] = worker["conclusion"] = "failure"
        status["status"] = "FAIL"
        feedback["commands"][0].update(status="FAIL", reason="EXIT_NONZERO", returncode=1)
        status["feedback_sha256"] = hashlib.sha256(canonical_json_bytes(feedback)).hexdigest()
        blobs = rebuild()
        row = result()
        self.assertEqual(row["incremental_api_usd"], 0, row)
        self.assertEqual(row["public_result"], "FAIL")
        self.assertIsNone(result(seal_override=dict(seal, task_pack_sha256="f"*64))["incremental_api_usd"])
        self.assertIsNone(result(read=lambda path: reader(path) + b"x")["incremental_api_usd"])
        self.assertEqual(result(run_override=dict(run, created_at="2026-01-01T00:00:00Z"))["missing"],
                         "RUN_BEFORE_PACK_PUBLICATION")
        # Valid ZIP digest but incomplete/inconsistent public receipt.
        previous = status.pop("authority")
        blobs = rebuild()
        self.assertIsNone(result()["incremental_api_usd"])
        status["authority"] = previous
        feedback["commands"][0]["reason"] = "different"
        blobs = rebuild()
        self.assertIsNone(result()["incremental_api_usd"])
        feedback["commands"][0]["reason"] = "EXIT_NONZERO"
        fmt["proposal_sha256"] = "e"*64
        blobs = rebuild()
        self.assertEqual(result()["missing"], "FORMAT_RECEIPT_MISMATCH")
        fmt["proposal_sha256"] = proposal_hash
        blobs = rebuild()
        expired.add(2)
        self.assertIsNone(result()["incremental_api_usd"])
        expired.clear()
        duplicate = True
        self.assertIsNone(result()["incremental_api_usd"])
        duplicate = False
        removed = names.pop(2)
        self.assertEqual(result()["missing"], "NATIVE_COST_BUNDLE_MISSING")
        names[2] = removed
        names[2] = (removed[0], 13)
        self.assertEqual(result()["missing"], "ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
        names[2] = removed
        # NO_ATTEMPT marker does not manufacture zero cost or spend a proof.
        names.pop(1)
        names.pop(2)
        names.pop(3)
        names[4] = ("native-no-attempt", 11)
        marker = {"schema_version": "LF_NATIVE_NO_ATTEMPT_V1", "task_id": "t1",
                  "run_id": 77, "attempt": 1, "reason": "PRE_ATTEMPT"}
        blobs[4] = archive({"no-attempt.json": marker})
        row = result()
        self.assertEqual(row["attempt_evidence"], "NO_ATTEMPT_MARKER")
        self.assertIsNone(row["incremental_api_usd"])
        marker["attempt"] = 2
        blobs[4] = archive({"no-attempt.json": marker})
        self.assertEqual(result()["attempt_evidence"], "UNATTESTED")
        # Format failure produces NO_ATTEMPT without executing Worker.
        marker["attempt"] = 1
        blobs[4] = archive({"no-attempt.json": marker})
        format_step["conclusion"] = "failure"
        assert_unknown("FORMAT_NO_ATTEMPT_WORKER_INCOMPATIBLE")
        job["steps"].remove(worker)
        row = result()
        self.assertEqual(row["attempt_evidence"], "NO_ATTEMPT_MARKER", row)
        self.assertIsNone(row["incremental_api_usd"])
        move(format_step, 13)
        assert_unknown("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")
        move(format_step, 4)
        format_step.pop("started_at")
        assert_unknown("ARTIFACT_PRODUCER_TIME_UNRESOLVED")

    def test_terminal_failed_partial_and_cancelled_use_effective_authority(self):
        from unittest.mock import patch
        from pilot.orchestrator import request_finalize as final
        r = Repo()
        mod = load(r.root)
        rev = r.git("rev-parse", "HEAD")
        merge = "a"*40
        objective = b"Implementar el objetivo\n"
        freeze = {"exercise_end_sha": rev, "intake_merge_sha": rev, "exercise_id": "req-101@" + rev,
                  "request_input_sha256": {"pilot/runs/req-101/request.md": hashlib.sha256(objective).hexdigest()},
                  "plan_lifetimes": [{"plan_sha": "b"*40, "lot_ids": ["OLD"], "status": "RETIRED_VERIFIED"}]}
        ledger = json.dumps({"entries": [{"request": "req-101", "lot": "A", "status": "ATTESTED"}]}).encode()
        proof = {"task": "b2", "max_attempts": 1, "run_ids": [44], "original_run_ids": [11, 22, 33]}
        for stage, exhaustion, expected in (
                ("FAILED_FINAL", {"B": proof}, ["INTEGRATED", "EXHAUSTED", "PENDING_AT_TERMINAL_DECISION"]),
                ("CANCELLED_FINAL", {}, ["INTEGRATED", "CANCELLED", "CANCELLED"])):
            with self.subTest(stage=stage), \
                    patch.object(final, "lot_registry", return_value=(["A", "B", "C"], {"A": merge})), \
                    patch.object(final, "read_state", return_value={"stage": stage, "terminal": {"exhaustion": exhaustion}}), \
                    patch.object(final.MainView, "read", side_effect=lambda path: objective if path.endswith("request.md") else ledger), \
                    patch.object(final, "evidence_records", return_value=[{"complete": True,
                        "evidence_sha256": "e"*64, "stages": {"PG-06": {"status": "CANDIDATE"}}}]), \
                    patch.object(final, "terminal_outcome", return_value={"stage": stage, "fingerprint": "f"*64}), \
                    patch.object(final, "verified_report", return_value="c"*64):
                result = mod.terminal_projection("req-101", rev, freeze, None)
            self.assertEqual(result["stage"], stage)
            self.assertEqual([row["lot_status"] for row in result["lots"]], expected)
            self.assertEqual(result["planned_count"], 3)
            self.assertEqual(result["integrated_count"], 1)
            self.assertEqual(result["historical_lots"][0]["lot_ids"], ["OLD"])
            self.assertEqual(result["report_sha256"], "c"*64)
            self.assertEqual(result["objective"]["text"], objective.decode())
            self.assertEqual(result["lots"][0]["cp37"], "CANDIDATE_ONLY")
            if stage == "FAILED_FINAL":
                self.assertEqual(result["lots"][1]["effective_exhaustion"], proof)
                self.assertNotIn("effective_exhaustion", result["lots"][2])

    def test_t7_unmerged_branches_require_tree_and_historical_intake(self):
        from datetime import datetime, timezone
        from pilot.orchestrator.pg06_baseline import REPO
        r = Repo()
        files = {f"pilot/runs/{p}/{name}": "{}" for p in ("req-101", "req-202")
                 for name in ("request.md", "request_meta.json")}
        r.commit(BOT, files)
        base = r.git("rev-parse", "HEAD")
        r.git("checkout", "-qb", "own-t7")
        r.commit(BOT, {"pilot/runs/req-101/lots.json": "{}"})
        own = r.git("rev-parse", "HEAD")
        r.git("checkout", "-qb", "other-t7", base)
        r.commit(BOT, {"pilot/runs/req-202/lots.json": "{}"})
        other = r.git("rev-parse", "HEAD")
        # A generic branch originally belonging to B acquires A input later.
        r.commit(BOT, {"pilot/runs/req-101/lots.json": "{}"})
        late = r.git("rev-parse", "HEAD")
        r.git("checkout", "-q", "main")
        mod = load(r.root)
        def pr(number, head, branch):
            return {"id": number, "number": number, "created_at": "2026-01-01T01:00:00Z",
                    "base": {"ref": "main", "repo": {"full_name": REPO}},
                    "head": {"ref": branch, "sha": head, "repo": {"full_name": REPO}}}
        prefix = "lf/generated-t7/" + base[:12]
        prs = [pr(5, own, prefix), pr(6, own, prefix + "-req-101"),
               pr(7, other, prefix), pr(8, other, prefix + "-req-101"),
               pr(9, late, prefix), pr(10, late, prefix)]
        prs += [{"id": n, "created_at": "2026-01-03T00:00:00Z"} for n in range(100, 194)]
        nodes, trees = {}, {}
        for sha in (own, other, late):
            tree = r.git("show", "-s", "--format=%T", sha)
            nodes["git/commits/" + sha] = {"sha": sha, "tree": {"sha": tree},
                                           "parents": [{"sha": other if sha == late else base}]}
            rows = []
            for line in r.git("ls-tree", "-r", sha).splitlines():
                meta, path = line.split("\t")
                mode, kind, blob = meta.split()
                rows.append({"path": path, "mode": mode, "type": kind, "sha": blob})
            trees["git/trees/" + tree + "?recursive=1"] = {"sha": tree, "truncated": False, "tree": rows}
        actor = {"id": 123, "login": "owner", "type": "User"}
        before = "2026-01-01T02:00:00Z"
        later = "2026-01-01T03:00:00Z"
        after = "2026-01-03T00:00:00Z"
        def platform_event(identifier, number, head, when):
            current = prs[number - 5]
            snapshot = dict(current, head=dict(current["head"], sha=head))
            return {"id": str(identifier), "type": "PullRequestEvent", "created_at": when,
                    "actor": actor, "payload": {"number": number, "action": "ready_for_review",
                                                "pull_request": snapshot}}
        platform = [platform_event(205, 5, own, before), platform_event(206, 6, own, before),
                    platform_event(207, 7, other, before), platform_event(208, 8, other, before),
                    platform_event(209, 9, other, before), platform_event(309, 9, late, after),
                    platform_event(210, 10, other, before), platform_event(310, 10, late, later)]
        def api(path):
            if path.startswith("pulls?"):
                if path.endswith("page=1"):
                    return prs
                raise OSError("later page unavailable")
            if path.startswith("events?"):
                return platform
            if path.startswith("issues/") and "/events?" in path:
                number = int(path.split("/")[1])
                events = [{"id": 1000 + number, "event": "ready_for_review",
                           "created_at": before, "actor": actor}]
                if number == 10:
                    events.append(dict(events[0], id=2000 + number, created_at=later))
                return events
            if path in nodes:
                return nodes[path]
            if path in trees:
                return trees[path]
            raise KeyError(path)
        found, missing = mod.prs_in_scope("req-101", {"tasks": [], "commits": [],
            "intake_merge_sha": base}, base, api, datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 2, tzinfo=timezone.utc))
        rows = {row["number"]: row for row in found}
        self.assertEqual([row["number"] for row in found
                          if row["ownership_status"] == "HISTORICAL_SNAPSHOT_VERIFIED"], [5, 6, 10])
        self.assertIn("PR_INVENTORY_PARTIAL", missing)
        self.assertIn("PR_TEMPORAL_OWNERSHIP_UNATTESTED:8", missing)
        self.assertEqual(rows[9]["head"], late)
        self.assertEqual(rows[9]["ownership_status"], "UNATTESTED")
        self.assertEqual(rows[9]["ownership_snapshots"][0]["head"], other)
        self.assertNotIn(own, r.git("rev-list", "--first-parent", base).splitlines())
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        observations = {e["event_id"]: e for e in mod.label_events(found, api=api, start=start, end=end)}
        for number in (5, 6):
            self.assertEqual(observations[1000 + number]["verdict"], "INTERVENTION")
            self.assertEqual(observations[1000 + number]["ownership_snapshot"]["head"], own)
        for number in (7, 8, 9, 10):
            self.assertEqual(observations[1000 + number]["attribution"], "UNATTRIBUTED")
            self.assertEqual(observations[1000 + number]["code"], "PR_EVENT_TEMPORAL_OWNERSHIP_UNATTESTED")
        self.assertEqual(observations[2010]["verdict"], "INTERVENTION")
        self.assertEqual(observations[2010]["ownership_snapshot"]["head"], late)
        # Missing feed cannot make the current head historical evidence.
        def unavailable(path):
            if path.startswith("events?"):
                raise OSError("unavailable")
            return api(path)
        uncertain, missing = mod.prs_in_scope("req-101", {"tasks": [], "commits": [],
            "intake_merge_sha": base}, base, unavailable, start, end)
        self.assertIn("PR_EVENT_SNAPSHOT_INVENTORY_UNAVAILABLE", missing)
        self.assertTrue(all(row["ownership_status"] == "UNATTESTED" for row in uncertain))
        self.assertTrue(all(event["verdict"] == "UNKNOWN" for event in
                            mod.label_events(uncertain, api=api, start=start, end=end)))
        # A historical CI run carries its own exact association. It must not
        # inherit the later ownership of the PR (even on the same branch).
        repo = {"full_name": REPO, "id": 1}
        def ci(number, head):
            branch = rows[number]["branch"]
            return {"id": 400 + number, "run_attempt": 1, "display_title": "ci",
                    "head_sha": head, "head_branch": branch, "repository": repo,
                    "head_repository": repo, "path": ".github/workflows/ci.yml",
                    "event": "pull_request", "created_at": before, "run_started_at": before,
                    "actor": actor, "triggering_actor": actor, "status": "completed", "conclusion": "success",
                    "pull_requests": [{"id": number, "number": number,
                                       "head": {"ref": branch, "sha": head, "repo": {"id": 1}},
                                       "base": {"ref": "main", "repo": {"id": 1}}}]}
        runs = [ci(5, own), ci(9, other)]
        def run_api(path):
            if path.startswith("actions/workflows/"):
                values = runs if "ci.yml" in path else []
                return {"total_count": len(values), "workflow_runs": values}
            if "/jobs?" in path:
                return {"total_count": 0, "jobs": []}
            if path.startswith("actions/runs/"):
                return next(row for row in runs if row["id"] == int(path.split("/")[2]))
            return api(path)
        observed, missing = mod.actions_history("req-101", {"tasks": [], "commits": []},
            found, {}, run_api, None, start, end)
        self.assertEqual([row["attribution"] for row in observed], ["REQUEST_LINKED", "UNATTRIBUTED"])
        self.assertEqual(observed[0]["ownership_snapshot"]["head"], own)
        self.assertIn("RUN_ATTRIBUTION_UNRESOLVED:409:1", missing)

    def test_global_t7_rerun_and_unbound_t40_never_become_request_interventions(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        sha = "a"*40
        repo = {"full_name": "paulozterra/lf-programming-sandbox", "id": 1}
        run = {"id": 77, "run_attempt": 2, "display_title": "T7 " + sha,
               "head_sha": sha, "head_branch": "main", "repository": repo, "head_repository": repo,
               "path": ".github/workflows/t7-request.yml", "event": "schedule",
               "created_at": "2026-01-01T11:55:00Z", "run_started_at": "2026-01-01T12:00:00Z",
               "actor": {"login": "github-actions[bot]", "type": "Bot"},
               "triggering_actor": {"login": "owner", "type": "User"},
               "status": "completed", "conclusion": "failure"}
        t40 = dict(run, id=78, event="workflow_dispatch", path=".github/workflows/exam-rehearsal.yml",
                   display_title="LF exam rehearsal")
        def api(path):
            if path.startswith("actions/workflows/"):
                rows = [run] if "t7-request.yml" in path else [t40] if "exam-rehearsal.yml" in path else []
                return {"total_count": len(rows), "workflow_runs": rows}
            if "/jobs?" in path:
                self.fail("global job durations must not be assigned")
            return dict(run, run_attempt=int(path.rsplit("/", 1)[1]))
        rows, missing = mod.actions_history("req-101", {"tasks": [], "commits": []}, [],
            {"intake_merge_sha": sha}, api, None, datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 2, tzinfo=timezone.utc))
        self.assertEqual([x["verdict"] for x in rows], ["OBSERVED_GLOBAL", "OBSERVED_GLOBAL"])
        self.assertEqual(rows[1]["actor"], "owner")
        self.assertTrue(all(not x["execution_intervals"] and x["wait_interval"] is None for x in rows))
        self.assertIn("T40_EXPLICIT_TASK_DISPATCH_UNATTRIBUTABLE", missing)
        self.assertIn("RUN_ATTRIBUTION_UNRESOLVED:77:2", missing)

    def test_scoped_policy_inputs_and_standalone_functional_change(self):
        from pilot.orchestrator.request_lifecycle import SUSPENDED
        r = Repo().exercise(pending=True, legacy=True)
        policy = "pilot/orchestrator/request_lifecycle_control.json"
        recovery = "pilot/orchestrator/lot_recovery.json"
        other = {"req-102": {"state": SUSPENDED, "authorization_pr": 91}}
        rec = {"request_id": "req-102", "lot_id": "SOL-9", "original_task": "z1",
               "successor_task": "z12", "original_run_ids": [1, 2, 3], "forgiven_run_ids": [],
               "max_additional_attempts": 1, "blocked_pr": 91, "blocked_pr_head": "a"*40}
        def control(rows):
            return json.dumps({"schema_version": "LF_REQUEST_LIFECYCLE_CONTROL_V1", "requests": rows})
        def recover(rows):
            return json.dumps({"schema_version": "LF_LOT_RECOVERY_V1", "recoveries": rows})
        foreign_path = "pilot/orchestrator/native_inputs/foreign.task.json"
        r.commit(PAULO, {policy: control(other), recovery: recover([rec]), foreign_path: "{}"})
        foreign = r.git("rev-parse", "HEAD")
        ours = dict(rec, request_id="req-101", lot_id="SOL-1", original_task="t1", successor_task="t12",
                    blocked_pr=92)
        r.commit(PAULO, {policy: control(dict(other, **{"req-101": {"state": SUSPENDED, "authorization_pr": 92}})),
                         recovery: recover([rec, ours])})
        own = r.git("rev-parse", "HEAD")
        own_input = "pilot/orchestrator/evidence_inputs/req-101/SOL-1.json"
        r.commit(PAULO, {r.template_path: "{}", own_input: "{}", foreign_path: "unrelated",
                         "pilot/orchestrator/evidence_inputs/req-102/SOL-1.json": "{}"})
        path = r.lots["lots"][0]["write_paths"][0]
        # Exact mixed-commit counterexample: own input + foreign task and
        # legacy input + shared functional path in the SAME commit.
        foreign_task = "pilot/worker_v08/native_tasks/foreign.json"
        r.commit(PAULO, {own_input: "{\"mixed\":true}", foreign_task: "{}",
                         foreign_path: "mixed foreign", path: "mixed functional change"})
        mixed = r.git("rev-parse", "HEAD")
        r.commit(PAULO, {path: "standalone shared change"})
        shared = r.git("rev-parse", "HEAD")
        mod = load(r.root)
        freeze = r.conditions()
        rows = mod.collect("req-101", shared, [x["task_id"] for x in freeze["historical_tasks"]], freeze=freeze)
        self.assertFalse(any(row["commit"] == foreign for row in rows["rows"]))
        self.assertEqual({row["path"] for row in rows["rows"] if row["commit"] == own}, {policy, recovery})
        self.assertTrue(any(row["path"] == r.template_path and row["verdict"] == "INTERVENTION"
                            for row in rows["rows"]))
        self.assertTrue(any(row["path"] == own_input for row in rows["rows"]))
        self.assertFalse(any(row["path"] == foreign_path or "req-102/" in row["path"] for row in rows["rows"]))
        matches = [row for row in rows["rows"] if row["commit"] == shared]
        self.assertEqual([row["verdict"] for row in matches], ["OBSERVED_SHARED"])
        self.assertNotIn(shared, rows["commits"])
        self.assertEqual(matches[0]["actor_kind"], "GIT_AUTHOR_METADATA")
        mixed_rows = {row["path"]: row for row in rows["rows"] if row["commit"] == mixed}
        self.assertEqual(set(mixed_rows), {own_input, path})
        self.assertEqual(mixed_rows[own_input]["verdict"], "INTERVENTION")
        self.assertEqual(mixed_rows[path]["verdict"], "OBSERVED_SHARED")
        self.assertIn(mixed, rows["commits"])
        self.assertIn("SHARED_FUNCTIONAL_ATTRIBUTION_UNRESOLVED:" + mixed, rows["missing"])

    def test_administrative_close_and_unknown_timing_are_separate(self):
        from datetime import datetime, timezone
        mod = load(Repo().root)
        decision = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
        issue = {"number": 101, "state": "open", "closed_at": None}
        def unavailable(_):
            raise OSError("offline")
        pending = mod._administrative_close(issue, decision, unavailable)
        self.assertEqual(pending["status"], "PENDING_OR_REOPENED")
        self.assertIsNone(pending["closed_at"])
        issue.update(state="closed", closed_at="2026-01-01T10:15:00Z")
        event = {"id": 91, "event": "closed", "created_at": issue["closed_at"],
                 "actor": {"login": "github-actions[bot]", "type": "Bot"}}
        closed = mod._administrative_close(issue, decision, lambda _: [event])
        self.assertEqual(closed["decision_to_close_seconds"], 900)
        self.assertEqual(closed["source_ref"], "issues/events/91")
        self.assertIsNone(mod._administrative_close(issue, decision, unavailable)["closed_at"])
        reopen = dict(event, id=92, event="reopened", created_at="2026-01-01T10:20:00Z")
        self.assertIsNone(mod._administrative_close(issue, decision, lambda _: [event, reopen])["closed_at"])
        self.assertIsNone(mod._union_seconds([]))
        self.assertEqual(mod._union_seconds([("2026-01-01T10:00:00Z", "2026-01-01T10:10:00Z"),
                                            ("2026-01-01T10:05:00Z", "2026-01-01T10:20:00Z")]), 1200)

    def test_existing_public_forgiveness_record_is_retained_without_recount(self):
        from pilot.orchestrator.pg06_baseline import REPO
        r = Repo().exercise()
        mod = load(r.root)
        path = "pilot/worker_v08/intake_defects/t1.json"
        data = {"schema_version": "LF_NATIVE_INTAKE_DEFECT_V1", "task": "t1",
                "code": "NATIVE_PUSH_PATCH_NOT_APPLICABLE", "base_head_sha": r.spec["base_head_sha"],
                "forgiven": [{"run_id": 77, "proposal_commit_sha": "a"*40,
                              "task_pack_sha256": r.meta["task_pack_sha256"]}],
                "reason": "synthetic public record"}
        r.git("checkout", "-qb", "defect")
        r.commit(BOT, {path: json.dumps(data)})
        r.merge(111)
        recorded = r.git("rev-parse", "HEAD")
        parents = r.git("show", "-s", "--format=%P", recorded).split()
        (r.root / path).unlink()
        r.commit(BOT, {})
        freeze = r.conditions()
        def api(route):
            if route != "pulls/111":
                raise KeyError(route)
            return {"number": 111, "merged": True, "merge_commit_sha": recorded,
                    "merged_at": "2026-01-01T03:00:00Z",
                    "base": {"ref": "main", "repo": {"full_name": REPO}},
                    "head": {"sha": parents[1], "repo": {"full_name": REPO}}}
        rows, missing = mod._forgiveness_history("req-101", freeze, r.git("rev-parse", "HEAD"), api)
        self.assertEqual(len(rows), 1, (rows, missing))
        self.assertEqual(rows[0]["record_commit"], recorded)
        self.assertEqual(rows[0]["run_ref"], "actions/runs/77")
        self.assertEqual(rows[0]["status"], "HISTORICAL_AUTHORIZATION_RECORD_VERIFIED")
        self.assertNotIn("effective_attempts", rows[0])



class BacklogTransferProjection(unittest.TestCase):
    """All authority, defect and receipt identities below are synthetic."""

    def setUp(self):
        from pilot.orchestrator.pg06_baseline import REPO
        self.repo = REPO
        self.mod = load(Repo().root)
        self.p = "req-101"
        self.rev = "e" * 40
        self.freeze = {"exercise_id": self.p + "@" + "a"*40, "intake_merge_sha": "a"*40,
                       "exercise_end_sha": "b"*40}
        self.terminal = {"stage": "FAILED_FINAL", "times": {
            "intake": {"merged_at": "2026-01-01T01:00:00Z"},
            "terminal_decision": {"sha": "b"*40, "merged_at": "2026-01-01T05:00:00Z"}}}
        self.records = [{"task_id": "t1", "run_id": 77, "record_commit": "c"*40,
                         "source_ref": "pilot/worker_v08/intake_defects/t1.json",
                         "proposal_commit_sha": "d"*40, "task_pack_sha256": "f"*64,
                         "platform_merge": {"sha": "c"*40, "merged_at": "2026-01-01T01:30:00Z"}}]
        self.defect = self.mod._backlog_defect(self.records[0], REPO)
        self.delegates = [{"authority": "GOBERNANZA_LF", "github_user_id": 987654321,
                           "github_login": "synthetic-governance",
                           "delegation_ref": "https://github.com/fixture/governance/blob/" + "9"*40 + "/delegation.json",
                           "valid_from": "2026-01-01T00:00:00Z", "valid_until": None}]

    def comment(self, cid=1, *, status="TRANSFERRED", time="2026-01-01T03:00:00Z",
                readback="2026-01-01T02:00:00Z", **changes):
        url = f"https://github.com/{self.repo}/issues/101#issuecomment-{cid}"
        body = {"repository": self.repo, "exercise_id": self.freeze["exercise_id"],
                "defect": self.defect, "status": status, "authority": "GOBERNANZA_LF"}
        if status == "TRANSFERRED":
            body.update(record_id=987, error_key="SYNTHETIC-DEFECT",
                        destination_ref="supabase://public.lf_backlog_errores_operativos/987",
                        readback_at=readback,
                        readback_evidence={"id": 987, "error_key": "SYNTHETIC-DEFECT",
                                           "evidencia_ref": self.defect["origin_ref"]})
        body.update(changes)
        return {"id": cid, "html_url": url,
                "issue_url": f"https://api.github.com/repos/{self.repo}/issues/101",
                "created_at": time, "updated_at": time, "body": "LF_BACKLOG_TRANSFER_V1\n"+json.dumps(body),
                "user": {"id": 987654321, "login": "synthetic-governance", "type": "User"}}

    def project(self, comments, *, delegates=None, source=True):
        from unittest.mock import patch
        def api(path):
            self.assertEqual(path, "issues/101/comments?per_page=100&page=1")
            return comments
        with patch.object(self.mod, "_backlog_delegations",
                          return_value=self.delegates if delegates is None else delegates), \
                patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}):
            return self.mod.backlog_transfers(self.p, self.rev, self.freeze, self.terminal,
                                              self.records, api if source else None)

    def test_identified_pending_and_absent_source(self):
        self.assertEqual(self.project([])["defects"][0]["status"], "IDENTIFIED")
        pending = self.project([self.comment(status="TRANSFER_PENDING")])
        self.assertEqual(pending["defects"][0]["status"], "TRANSFER_PENDING")
        missing = self.project([], source=False)
        self.assertEqual(missing["defects"][0]["status"], "UNKNOWN")
        self.assertIn("TRANSFER_SOURCE_UNAVAILABLE", missing["missing"])

    def test_valid_issuer_and_no_effective_delegation(self):
        result = self.project([self.comment()])
        row = result["defects"][0]
        self.assertEqual(row["status"], "TRANSFERRED")
        self.assertEqual(row["at_terminal"], "TRANSFERRED")
        self.assertEqual(row["exercise_evidence"][0]["verification"],
                         "AUTHORIZED_ATTESTATION_NOT_DIRECT_DB_READ")
        self.assertEqual(row["exercise_evidence"][0]["readback_ref"], self.comment()["html_url"])
        self.assertNotIn("readback_ref", json.loads(self.comment()["body"].split("\n",1)[1]))
        missing = self.project([self.comment()], delegates=[])
        self.assertEqual(missing["defects"][0]["status"], "UNKNOWN")
        self.assertEqual(missing["defects"][0]["invalid_publications"][0]["reason"],
                         "ISSUER_AUTHORITY_UNATTESTED")
        wrong = self.comment()
        wrong["user"] = dict(wrong["user"], id=987654322)
        wrong["author_association"] = "OWNER"
        self.assertEqual(self.project([wrong])["defects"][0]["status"], "UNKNOWN")

    def test_foreign_identity_incompatible_reference_and_edit(self):
        for comment in (self.comment(exercise_id="req-102@"+"a"*40),
                        self.comment(defect=dict(self.defect, run_id=88)),
                        self.comment(destination_ref="supabase://public.lf_backlog_errores_operativos/988"),
                        self.comment(readback_evidence={"id":987,"error_key":"SYNTHETIC-DEFECT",
                                                        "evidencia_ref":"https://github.com/fixture/other/issues/1"}),
                        self.comment(defect=dict(self.defect, run_id=77.0)),
                        self.comment(readback_ref="https://github.com/fixture/other/issues/1"),
                        dict(self.comment(), updated_at="2026-01-01T04:00:00Z")):
            with self.subTest(comment=comment["id"]):
                self.assertEqual(self.project([comment])["defects"][0]["status"], "UNKNOWN")
        foreign = self.project([self.comment(defect=dict(self.defect, defect_id="0"*64))])
        self.assertEqual(foreign["unmatched"][0]["reason"], "DEFECT_OR_ORIGIN_MISMATCH")

    def test_late_evidence_deduplication_and_conflicts(self):
        pending = self.comment(status="TRANSFER_PENDING")
        late = self.comment(2, time="2026-01-01T06:00:00Z", readback="2026-01-01T05:30:00Z")
        row = self.project([pending, late])["defects"][0]
        self.assertEqual(row["status"], "TRANSFERRED")
        self.assertEqual(row["at_terminal"], "TRANSFER_PENDING")
        self.assertEqual(len(row["maintenance_evidence"]), 1)
        duplicate = self.comment(3)
        row = self.project([self.comment(), duplicate])["defects"][0]
        self.assertEqual(row["status"], "TRANSFERRED")
        self.assertEqual(len(row["exercise_evidence"]), 2)
        conflict = self.comment(4, record_id=988,
                                destination_ref="supabase://public.lf_backlog_errores_operativos/988",
                                readback_evidence={"id": 988, "error_key": "SYNTHETIC-DEFECT",
                                                   "evidencia_ref": self.defect["origin_ref"]})
        self.assertEqual(self.project([self.comment(), conflict])["defects"][0]["status"], "UNKNOWN")
        # An edited or contradictory later receipt cannot rewrite earlier status.
        row = self.project([self.comment(), dict(conflict, created_at="2026-01-01T06:00:00Z",
                           updated_at="2026-01-01T06:00:00Z")])["defects"][0]
        self.assertEqual(row["at_terminal"], "TRANSFERRED")
        self.assertEqual(row["status"], "UNKNOWN")

    def _second_defect(self, *, same_origin=False):
        record = dict(self.records[0], run_id=78)
        if not same_origin:
            record.update(task_id="t2", source_ref="pilot/worker_v08/intake_defects/t2.json")
        self.records.append(record)
        return self.mod._backlog_defect(record, self.repo)

    def _second_receipt(self, defect, cid=2, **changes):
        return self.comment(cid, defect=defect, readback_evidence={
            "id": 987, "error_key": "SYNTHETIC-DEFECT", "evidencia_ref": defect["origin_ref"]},
            **changes)

    def test_cross_defect_same_readback_conflict_before_cutoff(self):
        other = self._second_defect()
        a, b, duplicate = self.comment(), self._second_receipt(other), self.comment(3)
        for comments in ([a, b, duplicate], [duplicate, b, a]):
            result = self.project(comments)
            self.assertEqual(len(result["defects"]), 2)
            for row in result["defects"]:
                self.assertEqual(row["status"], "UNKNOWN")
                self.assertEqual(row["reason"], "CROSS_DEFECT_READBACK_CONFLICT")
                self.assertEqual(row["at_terminal"], "UNKNOWN")
                self.assertEqual(row["at_terminal_reason"], "CROSS_DEFECT_READBACK_CONFLICT")
                self.assertEqual(row["observed_conflicts"], row["terminal_conflicts"])
                claims = row["observed_conflicts"][0]["claims"]
                self.assertEqual({claim["publication_ref"] for claim in claims},
                                 {c["html_url"] for c in comments})
                self.assertEqual({claim["defect_id"] for claim in claims},
                                 {self.defect["defect_id"], other["defect_id"]})
        self.assertEqual(self.terminal["stage"], "FAILED_FINAL")

    def test_cross_defect_late_conflict_does_not_rewrite_terminal(self):
        other = self._second_defect()
        a = self.comment()
        # Same observation, publication after the terminal decision.
        b = self._second_receipt(other, time="2026-01-01T06:00:00Z")
        prior = {r["defect"]["defect_id"]: r for r in self.project([a])["defects"]}
        result = self.project([b, a])
        for row in result["defects"]:
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertEqual(row["reason"], "CROSS_DEFECT_READBACK_CONFLICT")
            self.assertEqual(row["at_terminal"], prior[row["defect"]["defect_id"]]["at_terminal"])
            self.assertEqual(row["terminal_conflicts"], [])
            self.assertEqual(len(row["observed_conflicts"][0]["claims"]), 2)
        self.assertEqual(prior[self.defect["defect_id"]]["at_terminal"], "TRANSFERRED")
        self.assertEqual(self.terminal["stage"], "FAILED_FINAL")

    def test_cross_defect_compatible_consolidation_and_distinct_observations(self):
        other = self._second_defect(same_origin=True)
        a, b, duplicate = self.comment(), self._second_receipt(other), self.comment(3)
        for row in self.project([a, b, duplicate])["defects"]:
            self.assertEqual(row["status"], "TRANSFERRED")
            self.assertEqual(row["at_terminal"], "TRANSFERRED")
            self.assertEqual(row["observed_conflicts"], [])
        # Same canonical ID, changed scalar evidence at another instant.
        self.records.pop()
        other = self._second_defect()
        b = self._second_receipt(other, readback="2026-01-01T02:30:00Z")
        for row in self.project([a, b])["defects"]:
            self.assertEqual(row["status"], "TRANSFERRED")
            self.assertEqual(row["observed_conflicts"], [])
        # An invalid/unauthorized claim is not a cross-defect readback.
        b = self._second_receipt(other)
        b["user"] = dict(b["user"], id=987654322)
        rows = {r["defect"]["defect_id"]: r for r in self.project([a, b])["defects"]}
        self.assertEqual(rows[self.defect["defect_id"]]["status"], "TRANSFERRED")
        self.assertEqual(rows[other["defect_id"]]["status"], "UNKNOWN")
        self.assertEqual(rows[other["defect_id"]]["observed_conflicts"], [])

    def test_malformed_publication_and_pagination_do_not_block_report(self):
        deep = dict(self.comment(), body="LF_BACKLOG_TRANSFER_V1\n" + "["*2000 + "]"*2000)
        malformed = self.project([deep])
        self.assertEqual(malformed["unmatched"][0]["status"], "UNKNOWN")
        self.assertEqual(malformed["defects"][0]["status"], "IDENTIFIED")
        repeated = self.project([self.comment(), self.comment()])
        self.assertEqual(repeated["coverage"], "UNKNOWN")
        self.assertEqual(repeated["defects"][0]["status"], "UNKNOWN")
        self.assertIn("TRANSFER_SOURCE_UNAVAILABLE", repeated["missing"])

    def test_governed_config_without_implicit_delegate(self):
        from pilot.config import project_config
        r = Repo()
        cfg = project_config.load("sandbox")
        self.assertEqual(cfg.get("backlog_transfer_delegations", []), [])
        r.commit(BOT, {project_config.ACTIVE_PROJECT_PATH: json.dumps(
            {"schema_version":"LF_ACTIVE_PROJECT_V1","project_id":"sandbox"}),
            "pilot/config/projects/sandbox.json": json.dumps(cfg)})
        r.sync()
        mod = load(r.root)
        self.assertEqual(mod._backlog_delegations(r.git("rev-parse","HEAD")), [])
        bound = dict(cfg, backlog_transfer_delegations=self.delegates)
        r.commit(BOT, {"pilot/config/projects/sandbox.json": json.dumps(bound)})
        r.sync()
        self.assertEqual(mod._backlog_delegations(r.git("rev-parse","HEAD")), self.delegates)
        with self.assertRaises(project_config.ProjectConfigError):
            project_config.validate(dict(cfg, backlog_transfer_delegations=self.delegates*2))
        with self.assertRaises(project_config.ProjectConfigError):
            project_config.validate(dict(cfg, backlog_transfer_delegations=[
                dict(self.delegates[0], authority="SELF_DECLARED")]))

    def test_producer_and_renderer_keep_other_fields(self):
        from unittest.mock import patch
        r = Repo()
        r.commit(BOT, {"pilot/runs/req-101/request.md": "synthetic\n"})
        mod = load(r.root)
        rev = r.git("rev-parse", "HEAD")
        self.mod = mod
        frozen = dict(self.freeze, exercise_end_sha=rev, drift=[], missing=[], status="FIXTURE",
                      historical_tasks=[], task_seals=[])
        terminal = dict(self.terminal, exercise_id=frozen["exercise_id"], observed_stage="FAILED_FINAL",
                        planned_count=2, integrated_count=1, lots=[{"lot_id": "A", "merge_sha": "a"*40},
                        {"lot_id": "B", "merge_sha": None}], objective=None, report_sha256="1"*64,
                        exhaustion={"B": {"effective_budget": 1}}, historical_lots=[], historical_tasks=[],
                        recovery_history=[], forgiveness_history=[], missing=[])
        terminal["times"] = dict(self.terminal["times"], issue_created_at="2026-01-01T00:30:00Z",
                                 observed_end={"merged_at":"2026-01-01T05:00:00Z"},
                                 terminal_decision={"sha":rev,"merged_at":"2026-01-01T05:00:00Z"})
        late = self.comment(time="2026-01-01T06:00:00Z", readback="2026-01-01T05:30:00Z")
        def api(path):
            if path.startswith("issues/101/comments?"):
                return [late]
            raise KeyError(path)
        with patch.object(mod, "exercise_conditions", return_value=dict(frozen, historical_tasks=[{"task_id":"t1"}])), \
                patch.object(mod, "terminal_projection", return_value=terminal), \
                patch.object(mod, "_forgiveness_history", return_value=(self.records, [])), \
                patch.object(mod, "prs_in_scope", return_value=([], [])), \
                patch.object(mod, "label_events", return_value=[]), \
                patch.object(mod, "actions_history", return_value=([], [])), \
                patch.object(mod, "_backlog_delegations", return_value=self.delegates), \
                patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}):
            report = mod.report(self.p, rev, api=api)
        self.assertEqual(report["terminal"]["stage"], "FAILED_FINAL")
        self.assertEqual(report["terminal"]["integrated_count"], 1)
        self.assertEqual(report["terminal"]["report_sha256"], "1"*64)
        self.assertIsNone(report["costs"]["exercise_total_usd"])
        self.assertEqual(report["observed_intervention_count"], 0)
        self.assertEqual(report["backlog_transfers"]["defects"][0]["at_terminal"], "UNKNOWN")
        rendered = mod.markdown(report)
        self.assertIn("Mantenimiento posterior al límite terminal", rendered)
        self.assertIn("AUTHORIZED_ATTESTATION_NOT_DIRECT_DB_READ", rendered)
        self.assertIn("FAILED_FINAL", rendered)
        self.assertIn("Lotes planificados / integrados: 2 / 1", rendered)


    def test_cross_defect_conflict_preserves_failed_producer_and_renderer(self):
        from unittest.mock import patch
        r = Repo()
        r.commit(BOT, {"pilot/runs/req-101/request.md": "synthetic\n"})
        mod = load(r.root)
        rev = r.git("rev-parse", "HEAD")
        self.mod = mod
        frozen = dict(self.freeze, exercise_end_sha=rev, drift=[], missing=[], status="FIXTURE",
                      historical_tasks=[], task_seals=[])
        terminal = dict(self.terminal, exercise_id=frozen["exercise_id"], observed_stage="FAILED_FINAL",
                        planned_count=2, integrated_count=1, lots=[{"lot_id": "A", "merge_sha": "a"*40},
                        {"lot_id": "B", "merge_sha": None}], objective=None, report_sha256="1"*64,
                        exhaustion={"B": {"effective_budget": 1}}, historical_lots=[], historical_tasks=[],
                        recovery_history=[], forgiveness_history=[], missing=[])
        terminal["times"] = dict(self.terminal["times"], issue_created_at="2026-01-01T00:30:00Z",
                                 observed_end={"merged_at":"2026-01-01T05:00:00Z"},
                                 terminal_decision={"sha":rev,"merged_at":"2026-01-01T05:00:00Z"})
        other = self._second_defect()
        early = self.comment()
        late = self._second_receipt(other, time="2026-01-01T06:00:00Z")
        def api(path):
            if path.startswith("issues/101/comments?"):
                return [early, late]
            raise KeyError(path)
        with patch.object(mod, "exercise_conditions", return_value=dict(frozen, historical_tasks=[{"task_id":"t1"}])), \
                patch.object(mod, "terminal_projection", return_value=terminal), \
                patch.object(mod, "_forgiveness_history", return_value=(self.records, [])), \
                patch.object(mod, "prs_in_scope", return_value=([], [])), \
                patch.object(mod, "label_events", return_value=[]), \
                patch.object(mod, "actions_history", return_value=([], [])), \
                patch.object(mod, "_backlog_delegations", return_value=self.delegates), \
                patch.dict(os.environ, {"GITHUB_REPOSITORY": self.repo}):
            report = mod.report(self.p, rev, api=api)
        self.assertEqual(report["terminal"]["stage"], "FAILED_FINAL")
        self.assertEqual(report["terminal"]["integrated_count"], 1)
        self.assertEqual(report["terminal"]["report_sha256"], "1"*64)
        self.assertIsNone(report["costs"]["exercise_total_usd"])
        self.assertEqual(report["observed_intervention_count"], 0)
        rows = {row["defect"]["defect_id"]: row for row in report["backlog_transfers"]["defects"]}
        self.assertTrue(all(row["status"] == "UNKNOWN" for row in rows.values()))
        self.assertEqual(rows[self.defect["defect_id"]]["at_terminal"], "TRANSFERRED")
        self.assertEqual(rows[other["defect_id"]]["at_terminal"], "UNKNOWN")
        rendered = mod.markdown(report)
        self.assertIn("Mantenimiento posterior al límite terminal", rendered)
        self.assertIn("AUTHORIZED_ATTESTATION_NOT_DIRECT_DB_READ", rendered)
        self.assertIn("CROSS_DEFECT_READBACK_CONFLICT", rendered)
        self.assertIn("Contradicciones de evidencia observada", rendered)
        self.assertIn(early["html_url"], rendered)
        self.assertIn(late["html_url"], rendered)
        self.assertIn("FAILED_FINAL", rendered)
        self.assertIn("Lotes planificados / integrados: 2 / 1", rendered)


if __name__ == "__main__":
    unittest.main()
