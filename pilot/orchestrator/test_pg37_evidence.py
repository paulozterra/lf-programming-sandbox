"""CP3.7 offline candidate evidence and two-lot end-to-end report tests."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pg37_evidence import generate,render,trace_requirements,STAGES

SHA="a"*40
def analysis():
 return {"production_authority":False,"requirements":[{"requirement_id":"REQ-A-001"},{"requirement_id":"REQ-B-002"}]}
def packet(lot,path,req):
 return {"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":lot,"requirement_links":[{"path":path,"requirement_ids":[req],"evidence_ref":"fixture://visible"}],"producer_inputs":{}}
def stage(name,p):
 if name=="PG-13":return {"local_git_attacks":5,"production_freeze_verified":False}
 raise ValueError("PINNED_INPUT_MISSING:"+name)
def build(root,area):return [{"result":"PASS","check":area,"exit_code":0}]
def test_two_lots_full_report_no_fake_authority(tmp_path):
 records=[]
 for i,area,path,req in [(1,"DATA","db/migration/V001__test.sql","REQ-A-001"),
                         (2,"BACKEND","apps/time-service/src/main/java/x/X.java","REQ-B-002")]:
  lot={"id":f"L{i}","area":area,"write_paths":[path]}
  r=generate(tmp_path,"req",lot,SHA,{path},packet(lot["id"],path,req),
             analysis(),build_runner=build,stage_runner=stage)
  assert r["stages"]["PG-08"]["status"]=="LOCAL_CHECKS_PASS_PINNED_INPUT_BLOCKED"
  assert r["stages"]["PG-09"]["status"]=="BLOCKED"
  assert r["stages"]["PG-13"]["status"]=="LOCAL_TEST_PASS_ONLY"
  assert r["requirements"]["trace_candidate_only"]
  assert not r["complete"] and not r["production_authority"]
  records.append(r)
 report=render("req",records)
 assert "# H_REPORT — req" in report and "L1" in report and "L2" in report
 assert "REQ-A-001" in report and "REQ-B-002" in report
 assert "BLOCKED_EVIDENCE_INCOMPLETE" in report and "PG-14" in report
def test_requirements_unknown_or_orphan_block():
 p=packet("L1","db/X.sql","REQ-UNKNOWN")
 with pytest.raises(ValueError,match="UNKNOWN"):
  trace_requirements(analysis(),p,{"db/X.sql"})
 p=packet("L1","db/X.sql","REQ-A-001")
 with pytest.raises(ValueError,match="ORPHAN"):
  trace_requirements(analysis(),p,{"db/X.sql","db/Y.sql"})
def test_no_scope_or_authority_escapes(tmp_path):
 lot={"id":"L1","area":"DATA","write_paths":["db/X.sql"]}
 with pytest.raises(ValueError,match="DIFF_OUT_OF_SCOPE"):
  generate(tmp_path,"req",lot,SHA,{"vendor/X.java"},packet("L1","db/X.sql","REQ-A-001"),
           analysis(),build_runner=build,stage_runner=stage)
 with pytest.raises(ValueError,match="ANALYSIS_AUTHORITY"):
  generate(tmp_path,"req",lot,SHA,{"db/X.sql"},packet("L1","db/X.sql","REQ-A-001"),
           {"production_authority":True},build_runner=build,stage_runner=stage)
def test_original_producer_registry_versions():
 assert set(STAGES)=={"PG-06","PG-08","PG-09","PG-10","PG-11","PG-12","PG-13","PG-14"}
 assert STAGES["PG-09"][1].endswith("_v2")
 assert STAGES["PG-12"][1].endswith("_v2")
 assert STAGES["PG-14"][1].endswith("_v2")

def test_pg06_reuses_c4_without_granting_authority(monkeypatch):
 from pg37_evidence import run_stage
 fixture=Path(__file__).resolve().parents[1]/"lf_producers_pinned/pg06_preflight_candidate/tests"
 monkeypatch.syspath_prepend(str(fixture))
 from test_pg06_c1_c5_chain_v1 import make_chain
 x=make_chain()
 original={"pg05_exit":x["exit"],"pg01_currentness_binding":x["currentness"]}
 assert run_stage("PG-06",{"producer_inputs":{"PG-06":original}})==x["c1"]
 full=dict(original,toolchain_catalog=x["catalog"],environment_observations=x["env"],
           a7_material_front_coverage=x["a7"],solution_reversibility_plans=x["plans"],
           baseline_observations=x["baseline"])
 result=run_stage("PG-06",{"producer_inputs":{"PG-06":full}})
 assert result["baseline_candidate"]==x["c4"]
 assert result["production_authority"] is False
 assert result["baseline_candidate"]["build_lint_executed_by_this_component"] is False
 with pytest.raises(ValueError,match="SHAPE_DRIFT"):
  run_stage("PG-06",{"producer_inputs":{"PG-06":dict(original,baseline_observations=x["baseline"])}})


def _capture_fixture(tmp_path, monkeypatch, *, failure=False):
    """Real subprocess stdout/stderr/exit and Git objects; offline Actions API boundary."""
    import io, json, hashlib, os, zipfile
    from datetime import timedelta
    from unittest.mock import patch
    from pilot.orchestrator import pg06_baseline as baseline
    from pilot.orchestrator.test_intervention_report import Repo, BOT
    bins=tmp_path/"bin"
    bins.mkdir()
    count=tmp_path/"count"
    maven=bins/"mvn"
    maven.write_text('#!/bin/sh\n'
        'if [ "$1" = "-version" ]; then echo "Apache Maven 3.9.9"; exit 0; fi\n'
        'echo executed >> "$LF_CAPTURE_FIXTURE_COUNT"\n'
        'printf "visible stdout\\n"\n'
        'printf "visible stderr\\n" >&2\n'
        + ('exit 3\n' if failure else 'exit 0\n'))
    maven.chmod(0o755)
    java=bins/"java"
    java.write_text('#!/bin/sh\nprintf \'openjdk version "21.0.5"\\n\' >&2\n')
    java.chmod(0o755)
    temp=tmp_path/"runner"
    temp.mkdir()
    receipts=[]
    chain={}
    source_root=Path(__file__).resolve().parents[2]
    def before(r):
        r.commit(BOT,{".github/workflows/ci.yml":(source_root/".github/workflows/ci.yml").read_text(),
                      "pilot/orchestrator/pg06_baseline.py":"# deployed synthetic fixture\n"})
        sha=r.git("rev-parse","HEAD")
        monkeypatch.chdir(r.root)
        env={"PATH":str(bins)+":"+os.environ["PATH"],"LF_CAPTURE_FIXTURE_COUNT":str(count),
             "GITHUB_WORKSPACE":str(r.root),"GITHUB_REPOSITORY":baseline.REPO,
             "GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"push","GITHUB_JOB":"backend",
             "GITHUB_SHA":sha,"GITHUB_WORKFLOW_SHA":sha,
             "GITHUB_WORKFLOW_REF":baseline.REPO+"/.github/workflows/ci.yml@refs/heads/main",
             "GITHUB_RUN_ID":"1234","GITHUB_RUN_ATTEMPT":"1","RUNNER_TEMP":str(temp),
             "RUNNER_OS":"Linux","RUNNER_ARCH":"X64","ImageOS":"ubuntu24","ImageVersion":"fixture"}
        for key,value in env.items():monkeypatch.setenv(key,value)
        ids=["time-service-lint"] if failure else ["time-service-lint","time-service-build"]
        for ident in ids:
            assert baseline.capture(ident,baseline.COMMANDS[ident][4])==(3 if failure else 0)
            row=json.loads((temp/"pg06-baseline"/(ident+".json")).read_text())
            assert row["stdout_sha256"]==hashlib.sha256(b"visible stdout\n").hexdigest()
            assert row["stderr_sha256"]==hashlib.sha256(b"visible stderr\n").hexdigest()
            receipts.append(row)
        assert len(count.read_text().splitlines())==len(ids)
        monkeypatch.syspath_prepend(str(source_root/"pilot/lf_producers_pinned/pg06_preflight_candidate/tests"))
        import test_pg06_c1_c5_chain_v1 as pg06
        import test_pg05_chain_c1_c5_v1 as pg05
        def exit_():
            inputs=pg05.exit_fixture()
            inputs["target_binding"]={"repo_full_name":baseline.REPO,"base_head_sha":sha,
                                      "target_binding_ref":"fixture://exact-git-baseline"}
            return pg05.assemble_pg04_exit_candidate(**inputs)
        original=pg05.manifest
        def manifest(*args):
            m=original(*args);m["source_head_sha"]=sha;return m
        with patch.object(pg05,"pg04_real_exit",exit_),patch.object(pg05,"manifest",manifest),patch.object(pg06,"BASE",sha):
            chain.update(pg06.make_chain())
        monkeypatch.chdir(source_root)
        return {"pg05_exit":chain["exit"],"pg01_intake":{"status":"FIXTURE_UNATTESTED"},
                "production_authority":False}
    r=Repo().exercise(pending=True,before_intake=before)
    intake=r.git("log","--first-parent","--diff-filter=A","--format=%H","--","pilot/runs/req-101/request.md")
    sha=r.git("rev-parse",intake+"^1")
    head=r.git("rev-parse",intake+"^2")
    # Real captured times, second-resolution metadata as returned by Actions.
    stamp=baseline.stamp
    def iso(t):return t.replace(microsecond=0).isoformat().replace("+00:00","Z")
    start=min(stamp(row["started_at"]) for row in receipts)
    finish=max(stamp(row["finished_at"]) for row in receipts)
    created=iso(start-timedelta(seconds=5))
    cutoff=iso(finish+timedelta(seconds=20))
    run={"id":1234,"head_sha":sha,"head_branch":"main","event":"push",
         "path":".github/workflows/ci.yml","repository":{"full_name":baseline.REPO,"id":42},
         "head_repository":{"full_name":baseline.REPO,"id":42},
         "run_attempt":1,"status":"completed","conclusion":"failure" if failure else "success",
         "created_at":created}
    job={"id":601,"run_id":1234,"run_attempt":1,"head_sha":sha,
         "name":"backend (Maven verify)","status":"completed","conclusion":run["conclusion"],
         "started_at":created,"completed_at":iso(finish+timedelta(seconds=5)),"steps":[]}
    archives={}
    items=[]
    for i,row in enumerate(receipts,701):
        ident=row["command_id"]
        job["steps"].append({"name":baseline.COMMANDS[ident][2],"status":"completed",
                             "conclusion":"success" if row["exit_code"]==0 else "failure",
                             "started_at":iso(stamp(row["started_at"])),
                             "completed_at":iso(stamp(row["finished_at"]))})
        job["steps"].append({"name":"Publish PG06 baseline "+ident,"conclusion":"success"})
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr(ident+".json",json.dumps(row))
        archives[i]=buf.getvalue()
        items.append({"id":i,"name":"pg06-baseline-"+ident+"-a1","expired":False,
                      "digest":"sha256:"+hashlib.sha256(archives[i]).hexdigest(),
                      "workflow_run":{"id":1234,"head_sha":sha,"head_branch":"main",
                                      "repository_id":42,"head_repository_id":42},
                      "created_at":iso(finish+timedelta(seconds=2))})
    pr={"number":101,"merged":True,"merge_commit_sha":intake,"merged_at":cutoff,
        "base":{"ref":"main","repo":{"full_name":baseline.REPO}},
        "head":{"ref":"lf/request/req-101","repo":{"full_name":baseline.REPO},"sha":head}}
    responses={"pulls/101":pr,"commits/"+intake:{"sha":intake,
               "parents":[{"sha":sha},{"sha":head}],"commit":{"message":"Merge PR #101 via sandbox-train"}},
               "actions/workflows/ci.yml/runs?head_sha="+sha+"&per_page=100":
                   {"total_count":2,"workflow_runs":[dict(run,id=1235,created_at=iso(start-timedelta(seconds=1)),
                                                        conclusion="success"),run]},
               "actions/runs/1234/attempts/1":run,
               "actions/runs/1234/attempts/1/jobs?per_page=100":{"total_count":1,"jobs":[job]},
               "actions/runs/1234/artifacts?per_page=100":{"total_count":len(items),"artifacts":items}}
    calls=[]
    def api(path):
        calls.append(path)
        return responses[path]
    def archive(path):
        calls.append(path)
        return archives[int(path.split("/")[2])]
    return r,sha,intake,chain,responses,items,archives,api,archive,calls


def test_authentic_command_receipts_c4_cp37_t0(tmp_path,monkeypatch):
    import json
    from pilot.orchestrator import pg06_baseline as baseline
    from pilot.orchestrator.pg37_evidence import run_stage
    from pilot.orchestrator.test_intervention_report import BOT
    r,sha,intake,chain,_,_,_,api,archive,calls=_capture_fixture(tmp_path,monkeypatch)
    verified=baseline.readback(r.root,sha,intake,api=api,archive_reader=archive)
    assert len(verified)==2 and all(x["receipt"]["run_id"]==1234 for x in verified)
    assert not any("1235/attempts" in x for x in calls)
    full={"pg05_exit":chain["exit"],"pg01_currentness_binding":chain["currentness"],
          "toolchain_catalog":chain["catalog"],"environment_observations":chain["env"],
          "a7_material_front_coverage":chain["a7"],"solution_reversibility_plans":chain["plans"]}
    packets={}
    for lot in r.lots["lots"]:
        packet={"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":lot["id"],
                "requirement_links":[],"producer_inputs":{"PG-06":full}}
        packets[lot["id"]]=packet
    r.commit(BOT,{"pilot/orchestrator/evidence_inputs/req-101/"+sid+".json":json.dumps(p)
                  for sid,p in packets.items()})
    records=[]; entries=[]; files={}
    for lot in r.lots["lots"]:
        path=lot["write_paths"][0]
        r.commit(BOT,{path:"synthetic functional change"})
        merge=r.git("rev-parse","HEAD")
        def stage_(name,p):
            if name=="PG-06":return run_stage(name,p)
            raise ValueError("OFFLINE_NOT_EXECUTED")
        report=generate(r.root,"req-101",lot,merge,{path},packets[lot["id"]],r.analysis,
                        build_runner=lambda *_:[],stage_runner=stage_,
                        baseline_receipts=verified,baseline_lots=r.lots["lots"],
                        pg05_source=r.lots["pg06_source_inputs"])
        assert report["pg06_command_readback"]["candidate_corroborated"] is True
        candidate=report["stages"]["PG-06"]["evidence"]["baseline_candidate"]
        assert candidate["receipts_authenticated"] is False
        assert all(x["reported_result"]=="PASS" for x in candidate["command_reports"])
        assert "baseline_observations" not in full  # original packet unchanged
        records.append(report)
        entries.append({"request":"req-101","lot":lot["id"],"merge_sha":merge,"status":"ATTESTED"})
        files["pilot/runs/req-101/evidence/"+lot["id"]+"-"+merge[:12]+".json"]=json.dumps(report)
    files["pilot/registry/implemented.json"]=json.dumps({"entries":entries})
    files["pilot/runs/req-101/H_REPORT.md"]=render("req-101",records)
    r.commit(BOT,files)
    result=r.conditions(api,archive)
    assert result["pg06_receipt_status"]=="AUTHENTIC_EXACT_BASE_COMMAND_RECEIPTS_READ_BACK",result
    assert len(result["pg06_candidates"])==2,result
    assert all(x["external_command_receipts_corroborated"] for x in result["pg06_candidates"]),result
    assert result["pg06_baseline_status"]=="BASELINE_EXECUTION_NOT_ATTESTED"
    assert result["autonomy_certified"] is False


def test_receipt_negatives_and_real_failed_baseline(tmp_path,monkeypatch):
    import copy, json, io, zipfile, hashlib
    from pilot.orchestrator import pg06_baseline as baseline
    r,sha,intake,chain,responses,items,archives,api,archive,_=_capture_fixture(tmp_path,monkeypatch,failure=True)
    real=baseline.readback(r.root,sha,intake,api=api,archive_reader=archive)
    assert len(real)==1 and real[0]["receipt"]["exit_code"]==3
    assert baseline.lot_receipts(r.lots["lots"][0],real)[0]["result"]=="FAIL"
    with pytest.raises(ValueError,match="BUILD_LINT_COVERAGE"):
        baseline.observations_from_receipts(chain["exit"],r.lots["lots"],real)
    original=copy.deepcopy(items[0])
    raw=archives[701]
    for change in ({"expired":True},{"digest":"sha256:"+"0"*64},
                   {"created_at":"2099-01-01T00:00:00Z"},
                   {"workflow_run":dict(original["workflow_run"],head_sha="f"*40)},
                   {"workflow_run":dict(original["workflow_run"],repository_id=777)}):
        items[0]=dict(original,**change)
        with pytest.raises(ValueError,match="ARTIFACT_"):
            baseline.readback(r.root,sha,intake,api=api,archive_reader=archive)
    items[0]=original
    # A rehashed archive cannot turn a real failed Actions step into PASS.
    row=dict(real[0]["receipt"],exit_code=0)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:z.writestr(row["command_id"]+".json",json.dumps(row))
    archives[701]=buf.getvalue()
    items[0]=dict(original,digest="sha256:"+hashlib.sha256(archives[701]).hexdigest())
    with pytest.raises(ValueError,match="RECEIPT_MISMATCH"):
        baseline.readback(r.root,sha,intake,api=api,archive_reader=archive)
    archives[701]=raw
    items[0]=original
    with pytest.raises(ValueError,match="PREDECESSOR"):
        baseline.readback(r.root,intake,intake,api=api,archive_reader=archive)
    items.clear()
    responses["actions/runs/1234/artifacts?per_page=100"]["total_count"]=0
    assert baseline.readback(r.root,sha,intake,api=api,archive_reader=archive)==[]
