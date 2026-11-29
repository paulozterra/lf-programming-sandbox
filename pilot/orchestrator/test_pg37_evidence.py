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
    import io, json, hashlib, os, zipfile, subprocess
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
        # Install only the public runtime modules of the actual launcher in
        # the disposable repository, not historical executable code.
        deployed=(".github/workflows/ci.yml","pilot/workflow_entrypoint.py",
                  "pilot/orchestrator/pg06_baseline.py","pilot/orchestrator/pg37_evidence.py",
                  "pilot/train_handoff.py","pilot/config/project_config.py",
                  "pilot/config/active_project.json","pilot/config/projects/sandbox.json")
        r.commit(BOT,{path:(source_root/path).read_text() for path in deployed})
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
            result=subprocess.run([sys.executable,"-m","pilot.workflow_entrypoint",
                "pilot/orchestrator/pg06_baseline.py","--cwd",".","--capture",ident,
                "--",*baseline.COMMANDS[ident][4]],cwd=r.root,capture_output=True,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"})
            assert result.returncode==(3 if failure else 0),result.stderr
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
        job["steps"].append({"name":"Publish PG06 baseline "+ident,"conclusion":"success",
                             "started_at":iso(finish+timedelta(seconds=1)),
                             "completed_at":iso(finish+timedelta(seconds=4))})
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
    # Original S0 command proof survives independently. A post-plan packet
    # cannot prove S1/PG06 composition, even if its raw pinned chain is valid.
    assert not result["pg06_candidates"],result
    assert result["pg06_s0_inventory"]["selected"]["run_id"]==1234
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

def test_attempt_inventory_keeps_initial_failure(tmp_path,monkeypatch):
    import io,json,hashlib,os,subprocess,zipfile
    from datetime import timedelta
    from pilot.orchestrator import pg06_baseline as b
    r,sha,intake,_,responses,items,archives,api,archive,_=_capture_fixture(tmp_path,monkeypatch,failure=True)
    # Second real synthetic process, same snapshot, distinct attempt. API
    # metadata is deliberately a local fixture, not a GitHub CI execution.
    r.git("checkout","--detach",sha)
    runner=tmp_path/"runner2";runner.mkdir()
    maven=tmp_path/"bin/mvn"
    maven.write_text(maven.read_text().replace("exit 3","exit 0"))
    env={**os.environ,"GITHUB_RUN_ATTEMPT":"2","RUNNER_TEMP":str(runner),"PYTHONDONTWRITEBYTECODE":"1"}
    ident="time-service-lint"
    completed=subprocess.run([sys.executable,"-m","pilot.workflow_entrypoint",
        "pilot/orchestrator/pg06_baseline.py","--cwd",".","--capture",ident,"--",*b.COMMANDS[ident][4]],
        cwd=r.root,env=env,capture_output=True)
    assert completed.returncode==0
    row=json.loads((runner/"pg06-baseline"/(ident+".json")).read_text())
    def iso(t):return t.replace(microsecond=0).isoformat().replace("+00:00","Z")
    start=b.stamp(row["started_at"]);finish=b.stamp(row["finished_at"])
    run1=responses["actions/runs/1234/attempts/1"]
    run2=dict(run1,run_attempt=2,conclusion="success",run_started_at=iso(start))
    responses["actions/runs/1234/attempts/2"]=run2
    inv=responses["actions/workflows/ci.yml/runs?head_sha="+sha+"&per_page=100"]
    inv.update(total_count=1,workflow_runs=[run2])
    job={"id":602,"run_id":1234,"run_attempt":2,"head_sha":sha,
        "name":"backend (Maven verify)","status":"completed","conclusion":"success",
        "started_at":iso(start),"completed_at":iso(finish+timedelta(seconds=5)),
        "steps":[{"name":b.COMMANDS[ident][2],"status":"completed","conclusion":"success",
                  "started_at":iso(start),"completed_at":iso(finish)},
                 {"name":"Publish PG06 baseline "+ident,"conclusion":"success",
                  "started_at":iso(finish+timedelta(seconds=1)),
                  "completed_at":iso(finish+timedelta(seconds=4))}]}
    responses["actions/runs/1234/attempts/2/jobs?per_page=100"]={"total_count":1,"jobs":[job]}
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:z.writestr(ident+".json",json.dumps(row))
    archives[702]=buf.getvalue()
    items.append(dict(items[0],id=702,name="pg06-baseline-"+ident+"-a2",
        created_at=iso(finish+timedelta(seconds=2)),digest="sha256:"+hashlib.sha256(archives[702]).hexdigest()))
    responses["actions/runs/1234/artifacts?per_page=100"]["total_count"]=2
    cutoff=iso(finish+timedelta(seconds=30))
    history=b.readback_exact(r.root,sha,cutoff,api=api,archive_reader=archive)
    assert history["selected"]=={"run_id":1234,"run_attempt":1}
    assert history["handoff_acceptance"]=="NOT_ATTESTED"
    assert [a["command_status"][ident] for a in history["attempts"]]==["FAIL","PASS"]
    assert b.selected_receipts(history)[0]["receipt"]["exit_code"]==3
    assert all(a["command_status"]["time-service-build"]=="F1C_BASELINE_ARTIFACT_ABSENT" for a in history["attempts"])


def test_launcher_preserves_original_cwd_argv_exit_and_signal(tmp_path,monkeypatch):
    """The actual T9.4 wrapper, not just import smoke; no real CI command."""
    import json,os,signal,subprocess
    from pilot.orchestrator import pg06_baseline as baseline
    root=Path(__file__).resolve().parents[2]
    bins=tmp_path/"bin"
    bins.mkdir()
    log=tmp_path/"calls"
    fake=("#!"+sys.executable+"\nimport json,os,sys,signal\n"
          "with open(os.environ['LF_TEST_LOG'],'a') as f: f.write(json.dumps([os.getcwd(),os.environ.get('PWD'),sys.argv[1:],os.environ['LF_TEST_ENV']])+'\\n')\n"
          "if os.environ['LF_TEST_RC']=='signal': os.kill(os.getpid(),signal.SIGTERM)\n"
          "sys.exit(int(os.environ['LF_TEST_RC']))\n")
    # Backend invokes Maven; frontend's literal python3 is intercepted only
    # in the child PATH. The launcher itself uses the actual interpreter.
    for name in ("mvn","python3"):
        f=bins/name
        f.write_text(fake)
        f.chmod(0o755)
    env=dict(os.environ,PATH=str(bins)+":"+os.environ["PATH"],GITHUB_WORKSPACE=str(root),
             GITHUB_REF="refs/pull/935/merge",LF_TEST_LOG=str(log),LF_TEST_ENV="preserved",
             RUNNER_TEMP=str(tmp_path),PWD=str(root))
    for ident,rc in (("time-service-lint","7"),("next-build","0"),("next-lint","signal")):
        _,_,_,cwd,argv=baseline.COMMANDS[ident]
        result=subprocess.run([sys.executable,"-m","pilot.workflow_entrypoint",
                               "pilot/orchestrator/pg06_baseline.py","--cwd",cwd,"--capture",ident,
                               "--",*argv],cwd=root,env=dict(env,LF_TEST_RC=rc))
        assert result.returncode==(-signal.SIGTERM if rc=="signal" else int(rc))
        observed=json.loads(log.read_text().splitlines()[-1])
        assert observed==[str(root/cwd),str(root/cwd),argv[1:],"preserved"]
    assert len(log.read_text().splitlines())==3
    assert not (tmp_path/"pg06-baseline").exists()
    result=subprocess.run([sys.executable,"-m","pilot.workflow_entrypoint",
                           "pilot/orchestrator/pg06_baseline.py","--cwd",".","--capture","next-lint",
                           "--",*baseline.COMMANDS["next-lint"][4]],cwd=root,env=dict(env,LF_TEST_RC="0"))
    assert result.returncode==2 and len(log.read_text().splitlines())==3


def test_s1_preseal_original_packet_through_historical_consumers(tmp_path,monkeypatch):
    """Offline-only complete compatible originals, real command process,
    synthetic Git/Actions history. No authority or exercise execution."""
    import copy,hashlib,io,json,zipfile
    from datetime import timedelta
    from unittest.mock import patch
    from pilot.orchestrator import pg06_baseline as b,plan_lots,intake
    from pilot.orchestrator.native_lot_registration import canonical as plan_canonical
    from pilot.orchestrator.test_intervention_report import BOT
    from pilot.orchestrator.pg37_evidence import run_stage
    r,s0,h,_,responses,_,archives,api,archive,_=_capture_fixture(tmp_path,monkeypatch)
    # Start from the synthetic intake, not from its provisional fixture plan.
    r.git("reset","--hard",h)
    r.commit(BOT,{"separate-target.txt":"S1, not H or S0"})
    s1=r.git("rev-parse","HEAD")
    assert len({s0,h,s1})==3
    # Capture on S1 with the real fake Maven subprocess; timestamps below
    # simulate platform time, not real Actions execution.
    import os
    cutoff=b.stamp(responses["pulls/101"]["merged_at"])
    t=cutoff+timedelta(seconds=30)
    def iso(t): return t.replace(microsecond=0).isoformat().replace("+00:00","Z")
    clock=iter(iso(t+timedelta(seconds=n)) for n in (1,2,3,4))
    monkeypatch.setattr(b,"now",lambda:next(clock))
    monkeypatch.chdir(r.root)
    monkeypatch.setenv("GITHUB_SHA",s1)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA",s1)
    monkeypatch.setenv("GITHUB_RUN_ID","2234")
    runner=tmp_path/"s1-runner"
    runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP",str(runner))
    receipts=[]
    for ident in ("time-service-lint","time-service-build"):
        assert b.capture(ident,b.COMMANDS[ident][4])==0
        receipts.append(json.loads((runner/"pg06-baseline"/(ident+".json")).read_text()))
    monkeypatch.chdir(Path(__file__).resolve().parents[2])
    run=dict(responses["actions/runs/1234/attempts/1"],id=2234,head_sha=s1,
             created_at=iso(t),run_started_at=iso(t))
    responses[f"actions/workflows/ci.yml/runs?head_sha={s1}&per_page=100"]={"total_count":1,"workflow_runs":[run]}
    responses["actions/runs/2234/attempts/1"]=run
    job={"id":602,"run_id":2234,"run_attempt":1,"head_sha":s1,"name":"backend (Maven verify)",
         "status":"completed","conclusion":"success","started_at":iso(t),
         "completed_at":iso(t+timedelta(seconds=15)),"steps":[]}
    items=[]
    for i,row in enumerate(receipts,801):
        ident=row["command_id"]
        job["steps"] += [{"name":b.COMMANDS[ident][2],"status":"completed","conclusion":"success",
                          "started_at":row["started_at"],"completed_at":row["finished_at"]},
                         {"name":"Publish PG06 baseline "+ident,"conclusion":"success",
                          "started_at":iso(t+timedelta(seconds=5)),"completed_at":iso(t+timedelta(seconds=12))}]
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:z.writestr(ident+".json",json.dumps(row))
        archives[i]=buf.getvalue()
        items.append({"id":i,"name":"pg06-baseline-"+ident+"-a1","expired":False,
                      "digest":"sha256:"+hashlib.sha256(archives[i]).hexdigest(),
                      "workflow_run":{"id":2234,"head_sha":s1,"head_branch":"main",
                                      "repository_id":42,"head_repository_id":42},
                      "created_at":iso(t+timedelta(seconds=8))})
    responses["actions/runs/2234/attempts/1/jobs?per_page=100"]={"total_count":1,"jobs":[job]}
    responses["actions/runs/2234/artifacts?per_page=100"]={"total_count":2,"artifacts":items}
    responses["actions/runs/3333/attempts/1"]={"id":3333,"run_attempt":1,"repository":{"full_name":b.REPO},
        "head_repository":{"full_name":b.REPO},"head_branch":"main","head_sha":h,
        "path":".github/workflows/t7-request.yml","event":"workflow_dispatch",
        "created_at":iso(t+timedelta(seconds=20)),"run_started_at":iso(t+timedelta(seconds=21))}
    context=b.plan_capture(r.root,"req-101",s1,api=api,archive_reader=archive,run_id=3333,run_attempt=1)
    assert (context["s0"],context["h"],context["s1"])==(s0,h,s1)
    assert len(b.selected_receipts(context["s1_inventory"]))==2
    # Produce PG05 using the actual pinned producers from compatible offline
    # scope fixtures, not by resigning a fabricated PG05 result.
    import test_pg06_c1_c5_chain_v1 as pg06
    import test_pg05_chain_c1_c5_v1 as pg05
    def exit_():
        inputs=pg05.exit_fixture()
        inputs["target_binding"]={"repo_full_name":b.REPO,"base_head_sha":s1,
                                  "target_binding_ref":"fixture://exact-s1"}
        return pg05.assemble_pg04_exit_candidate(**inputs)
    real_resources=pg05.resources
    def resources(exit_obj):
        rows=real_resources(exit_obj)
        for row in rows:
            for scope in row["resolved_scopes"]:
                for resource in scope["resources"]:
                    resource["identity"]="apps/time-service/"+resource["identity"]
        return rows
    real_manifest=pg05.manifest
    def manifest(*args):
        m=real_manifest(*args);m["source_head_sha"]=s1;return m
    with patch.object(pg05,"pg04_real_exit",exit_),patch.object(pg05,"resources",resources),patch.object(pg05,"manifest",manifest),patch.object(pg06,"BASE",s1):
        chain=pg06.make_chain()
    pg05_exit=chain["exit"]
    # Original compatible source fixture; independent expected catalog version,
    # observed actual interpreter version, and original A7/rollback plans.
    package=copy.deepcopy(r.analysis)
    current=copy.deepcopy(chain["currentness"])
    a7=copy.deepcopy(chain["a7"])
    a7["currentness_refs"]=[current["pg01_decision_ref"]]
    a7.pop("artifact_sha256")
    a7["coverage_fingerprint_sha256"]=b.digest(a7)
    a7_manifest=copy.deepcopy(chain["a7"])
    a7_manifest["artifact_sha256"]=b.digest(a7)
    a7_manifest["currentness_refs"]=a7["currentness_refs"]
    snap={"material_front_coverage":a7,"source_snapshot_inputs":{"A7":b.digest(a7)},
          **{key:current[key] for key in ("snapshot_schema_digest_sha256","authority_fingerprint_sha256","source_snapshot_sha256")}}
    current["context_sha256"]=b.digest(snap)
    package["programming_context_snapshot"]=snap
    next(x for x in package["stage_trace"] if x["stage"]=="A7")["output_sha256"]=b.digest(a7)
    cat,env=copy.deepcopy(chain["catalog"]),copy.deepcopy(chain["env"])
    # Independently declared expected tool version from offline interpreter
    # fixture; observation comes only from actual captured command env.
    import platform
    cat["requirements"][0]["version_exact"]=platform.python_version()
    env["observations"][0]["reported_version"]=receipts[0]["environment"]["tool_versions"]["python"]["reported_version"]
    full={"pg05_exit":pg05_exit,"pg01_currentness_binding":current,"toolchain_catalog":cat,
          "environment_observations":env,"a7_material_front_coverage":a7_manifest,
          "solution_reversibility_plans":chain["plans"]}
    reqs=[x["requirement_id"] for x in package["requirements"]]
    lots=copy.deepcopy(r.lots)
    lots["lots"]=[{"id":sol["solution_id"],"area":"BACKEND","depends_on":[],
                  "write_paths":[res["identity"] for res in sol["write_resources"]],
                  "requirement_ids":reqs,"pg04_exit_sha256":pg05_exit["source_hashes"]["pg04_exit"],
                  "pg05_c2_sha256":pg05_exit["source_hashes"]["pg05_c2"]}
                 for sol in pg05_exit["solutions"]]
    fixture={"target_binding":pg05_exit["target_binding"]}
    lots.update(analysis_sha256=hashlib.sha256(intake.canonical(package)).hexdigest(),
                atomized_inputs_sha256=plan_lots.digest(fixture),
                producer_outputs_sha256={"PG05_EXIT":plan_lots.digest(pg05_exit)})
    pg01={"status":"FIXTURE_UNATTESTED"}
    prefix="pilot/runs/req-101/"
    def record_merge(number,branch,when):
        sha=r.git("rev-parse","HEAD")
        parents=r.git("show","-s","--format=%P",sha).split()
        responses[f"pulls/{number}"]={"number":number,"merged":True,"merge_commit_sha":sha,"merged_at":iso(when),
            "base":{"ref":"main","repo":{"full_name":b.REPO}},
            "head":{"ref":branch,"repo":{"full_name":b.REPO},"sha":parents[1]}}
        responses["commits/"+sha]={"sha":sha,"parents":[{"sha":v} for v in parents],
            "commit":{"message":f"Merge PR #{number} via sandbox-train"}}
        return sha
    # An independently frozen original packet source prior to plan seal,
    # on a separate Git object (a packet cannot contain its own Git SHA).
    packets={lot["id"]:{"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":lot["id"],
                       "requirement_links":[],"producer_inputs":{"PG-06":copy.deepcopy(full)}} for lot in lots["lots"]}
    r.git("checkout","-qb","source")
    r.commit(BOT,{"pilot/orchestrator/evidence_inputs/req-101/"+sid+".json":b.canonical(packet).decode()+"\n"
                  for sid,packet in packets.items()})
    r.merge(102)
    source=record_merge(102,"lf/chg-offline-fixture",t+timedelta(seconds=25))
    responses["issues/102/events?per_page=100&page=1"]=[{"id":102,"event":"labeled",
        "label":{"name":"ready-to-merge"},"actor":{"login":b.REPO.split("/")[0]},
        "created_at":iso(t+timedelta(seconds=24))}]
    # Generate the evidence field before the existing plan seal.
    lots["pg06_source_inputs"]=b.compose_plan_inputs(r.root,"req-101",lots,package,fixture,pg01,pg05_exit,
        a7_original=a7,context=context,packet_source_sha=source)
    again=b.compose_plan_inputs(r.root,"req-101",lots,package,fixture,pg01,pg05_exit,
        a7_original=a7,context=context,packet_source_sha=source)
    assert b.canonical(again)==b.canonical(lots["pg06_source_inputs"])
    plan={"schema_version":"CP36_CHAIN_PLAN_V1","request_id":"req-101","production_authority":False,
          "lots_sha256":hashlib.sha256(plan_canonical(lots)).hexdigest(),
          "bindings":[{"lot_id":lot["id"],"task_name":f"t{i+1}",
                       "template_path":prefix+f"templates/t{i+1}.task.json",
                       "holdout_metadata_path":prefix+f"claude_meta/t{i+1}.json"} for i,lot in enumerate(lots["lots"])]}
    branch="lf/generated-t7/"+s1[:12]+"-req-101"
    r.git("checkout","-qb",branch,s1)
    r.commit(BOT,{prefix+"analysis.json":intake.canonical(package).decode(),prefix+"lots.json":intake.canonical(lots).decode(),
                  prefix+"atomized_inputs.json":intake.canonical(fixture).decode(),prefix+"chain_plan.json":plan_canonical(plan).decode(),
                  prefix+"state.json":json.dumps({"stage":"LOTS_PLANNED","request_id":"req-101",
                      "lots_sha256":hashlib.sha256(intake.canonical(lots)).hexdigest(),"pg01":pg01})})
    r.merge(103)
    seal=record_merge(103,branch,t+timedelta(seconds=30))
    # Only the unavailable original producer boundary is substituted by
    # compatible offline inputs. Historical Git/Actions checks are real code.
    monkeypatch.setattr(b,"reproduce_sources",lambda *args,**kwargs:(fixture,pg01,pg05_exit,a7))
    before=b.historical_inputs(r.root,"req-101",seal,api=api,archive_reader=archive)
    assert before["composition_status"]=="ORIGINAL_INPUTS_SOURCE_ONLY",before
    assert len(before["s1_receipts"])==2
    records=[];entries=[];files={}
    for i,lot in enumerate(lots["lots"],1):
        path=lot["write_paths"][0]
        branch=f"lf/native-integration/t{i}-run-{500+i}"
        r.git("checkout","-qb",branch)
        r.commit(BOT,{path:"synthetic integration only"})
        r.merge(103+i)
        merge=record_merge(103+i,branch,t+timedelta(seconds=40+i))
        bound=b.historical_inputs(r.root,"req-101",merge,lot_id=lot["id"],merge_sha=merge,api=api,archive_reader=archive)
        effective,summary=b.historical_projection(bound,lot)
        assert effective is not None,summary
        assert summary["composition_status"]=="COMPATIBLE_SOURCE_ONLY_CANDIDATE"
        report=generate(r.root,"req-101",lot,merge,{path},bound["packets"][lot["id"]],package,
                        build_runner=lambda *_:[],stage_runner=lambda name,p:run_stage(name,p) if name=="PG-06" else stage(name,p),
                        historical_binding=bound)
        assert report["pg06_command_readback"]["candidate_corroborated"] is True,report
        assert report["stages"]["PG-06"]["evidence"]["baseline_candidate"]["receipts_authenticated"] is False
        assert report["pg06_plan_binding"]["original_packet_sha256"]==b.digest(packets[lot["id"]])
        assert report["pg06_plan_binding"]["derived_packet_sha256"]!=b.digest(packets[lot["id"]])
        records.append(report)
        entries.append({"request":"req-101","lot":lot["id"],"merge_sha":merge,"status":"ATTESTED"})
        files[prefix+"evidence/"+lot["id"]+"-"+merge[:12]+".json"]=json.dumps(report)
    files["pilot/registry/implemented.json"]=json.dumps({"entries":entries})
    files[prefix+"H_REPORT.md"]=render("req-101",records)
    r.commit(BOT,files)
    result=r.conditions(api,archive)
    assert len(result["pg06_candidates"])==len(lots["lots"]),result
    assert all(x["base_head_sha"]==s1 and x["external_command_receipts_corroborated"] for x in result["pg06_candidates"])
    assert result["pg06_baseline_status"]=="BASELINE_EXECUTION_NOT_ATTESTED" and not result["autonomy_certified"]
    # Negative semantic originals: receipt capture remains independently
    # available even when C1/C3 composition is impossible.
    for key in ("pg01_currentness_binding","a7_material_front_coverage","solution_reversibility_plans"):
        bad=copy.deepcopy(before)
        bad["packets"][lots["lots"][0]["id"]]["producer_inputs"]["PG-06"].pop(key)
        bad["missing_by_lot"][lots["lots"][0]["id"]].append(key)
        effective,info=b.historical_projection(bad,lots["lots"][0])
        assert effective is None and len(info["command_receipts"])==2
    # Late changes, even if reverted exactly, cannot establish original source.
    path="pilot/orchestrator/evidence_inputs/req-101/"+lots["lots"][0]["id"]+".json"
    r.commit(BOT,{path:"{}"})
    r.commit(BOT,{path:b.canonical(packets[lots["lots"][0]["id"]]).decode()+"\n"})
    late=b.historical_inputs(r.root,"req-101",r.git("rev-parse","HEAD"),api=api,archive_reader=archive)
    assert late["composition_reason"]=="F1C_BASELINE_PACKET_LEGACY_DRIFT_OR_LATE",late
    # Expired S1 artifact remains recorded but is no longer verified.
    items[0]["expired"]=True
    expired=b.historical_inputs(r.root,"req-101",seal,api=api,archive_reader=archive)
    assert expired["s1_readback"]["status"]=="ORIGINAL_RECEIPTS_UNRESOLVED"
    assert len(expired["s1_receipts"])==1
