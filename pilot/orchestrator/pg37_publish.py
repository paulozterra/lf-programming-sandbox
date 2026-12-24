#!/usr/bin/env python3
"""Publish CP3.7 per-request H_REPORT draft after a verified Train merge."""
from __future__ import annotations
import argparse,json,os,subprocess
import importlib.util
from pathlib import Path
import chain_lots
from pilot.orchestrator.request_lifecycle import request_state, RequestStateError, OPEN, inactive_reason, require_open
import pg37_evidence
from pg37_evidence import generate,render,canonical,digest,validate_record
from pilot.config.project_config import storage_path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT=Path(__file__).resolve().parents[2]
BOT_LOGINS=(route_identity.ACTIONS_BOT_ALIASES[0],route_identity.ACTIONS_BOT,route_identity.ACTIONS_BOT_ALIASES[1])
READY_LABEL="ready-to-merge"
CONTENT_CURRENT="CP37_CONTENT_CURRENT"


def evidence_drafts(request,head):
 """CHG-0851: open H_REPORT drafts of this request. Returns (stale, kept):
 stale are bot drafts anchored to an older main, which are refreshed by
 content; kept are every other draft (same main or not bot-authored), which
 are never touched, as before."""
 prefix=f"lf/evidence/{request}-"
 rows=json.loads(chain_lots.run("gh","pr","list","--repo",chain_lots.REPO,"--state","open",
                                "--limit","100","--json","number,headRefName,author,labels"))
 if not isinstance(rows,list):raise ValueError("CP37_PENDING_DRAFT_LIST_INVALID")
 stale,kept=[],[]
 for item in rows:
  if not isinstance(item,dict):raise ValueError("CP37_PENDING_DRAFT_LIST_INVALID")
  ref=str(item.get("headRefName",""))
  if not ref.startswith(prefix):continue
  login=str((item.get("author") or {}).get("login",""))
  if (type(item.get("number")) is int and ref!=prefix+head[:12]
      and login in BOT_LOGINS):
   names={str(x.get("name","")) for x in item.get("labels") or [] if isinstance(x,dict)}
   stale.append({"number":item["number"],"branch":ref,"labeled":READY_LABEL in names})
  else:
   kept.append(ref)
 return stale,kept


def report_files(root,request,new,summary):
 """The bytes a new H_REPORT draft would add: new evidence and H_REPORT.md."""
 rel=(storage_path("requests_root",root=root)/request).relative_to(root).as_posix()
 files={f"{rel}/evidence/{row['lot_id']}-{row['merge_sha'][:12]}.json":canonical(row)+b"\n"
        for row in new}
 files[f"{rel}/H_REPORT.md"]=summary.encode("utf-8")
 return files


def draft_files(root,branch,request):
 """The request files an existing draft adds or changes against its own
 base (its CHG and CAMBIOS.md are not report content)."""
 rel=(storage_path("requests_root",root=root)/request).relative_to(root).as_posix()
 remote=f"refs/remotes/origin/{branch}"
 chain_lots.run("git","fetch","--no-tags","origin",f"+refs/heads/{branch}:{remote}",cwd=root)
 base=chain_lots.run("git","merge-base","HEAD",remote,cwd=root)
 names=chain_lots.run("git","diff","--name-only","--no-renames",base,remote,"--",rel,cwd=root).splitlines()
 files={}
 for name in names:
  shown=subprocess.run(["git","show",f"{remote}:{name}"],cwd=root,stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL,timeout=120)
  if shown.returncode!=0:raise ValueError("CP37_DRAFT_CONTENT_UNREADABLE")
  files[name]=shown.stdout
 return files


def keep_current(number,head):
 """Same content on the current main: keep the draft (the Train updates it
 from main when it merges) and say so once per main."""
 marker=f"<!-- {CONTENT_CURRENT} main={head} -->"
 bodies=chain_lots.run("gh","api",f"repos/{chain_lots.REPO}/issues/{number}/comments?per_page=100",
                       "--jq",".[].body")
 if marker in bodies:return
 chain_lots.run("gh","pr","comment",str(number),"--repo",chain_lots.REPO,"--body",
  f"{marker}\n{CONTENT_CURRENT}: regenerado sobre main `{head[:12]}`, el H_REPORT y las evidencias "
  "son idénticos byte a byte a los de este borrador; se conserva. El Train lo actualiza con main al integrarlo.")


def replace_drafts(request,old,info,head):
 """Different content on the current main: the new draft supersedes the old
 ones. A ready-to-merge label is not carried over: the new draft must be
 reviewed again."""
 url=str(info.get("draft_pr",""))
 labeled=[d["number"] for d in old if d["labeled"]]
 for draft in old:
  require_open(request,chain_lots.lifecycle_api,root=ROOT)
  text=(f"Superado por {url}: sobre main `{head[:12]}` el H_REPORT o las evidencias cambiaron "
        "(regeneración por contenido, CHG-0851).")
  if draft["labeled"]:
   text+=(" Este borrador tenía `ready-to-merge`: el nuevo nace sin etiqueta y hay que "
          "revisarlo y etiquetarlo de nuevo.")
  chain_lots.run("gh","pr","close",str(draft["number"]),"--repo",chain_lots.REPO,
                 "--delete-branch","--comment",text)
 if url:
  note=("Reemplaza a "+", ".join(f"#{d['number']}" for d in old)+
        f" (contenido distinto sobre main `{head[:12]}`).")
  if labeled:
   note+=(" "+", ".join(f"#{n}" for n in labeled)+" tenía `ready-to-merge`: este borrador nace "
          "sin etiqueta; requiere revisión del owner antes de etiquetarlo.")
  chain_lots.run("gh","pr","comment",url,"--repo",chain_lots.REPO,"--body",note)
 return [d["number"] for d in old]
def _state(folder):
 path=folder/"state.json"
 if path.is_symlink() or not path.is_file():return None
 return json.loads(path.read_text("utf-8"))
def _cp37(function,*args):
 # CHG-1043: the shared inputs keep CP3.7's own error codes.
 try:return function(*args)
 except ValueError as exc:
  if str(exc)=="REPORT_RULE_LEDGER_INVALID":raise ValueError("CP37_RULE_LEDGER_INVALID") from None
  if str(exc)=="REPORT_VISUAL_LEDGER_INVALID":raise ValueError("CP37_VISUAL_LEDGER_INVALID") from None
  raise
def closure_ledger(folder):
 """CHG-0911: the closure rule ledger CHAIN_COMPLETE stored in state.json
 (new requests only); the H_REPORT shows it rule by rule."""
 return _cp37(pg37_evidence.closure_rule_ledger,_state(folder))
def closure_visual(folder):
 """CHG-1007: the closure visual ledger CHAIN_COMPLETE stored in state.json."""
 return _cp37(pg37_evidence.closure_visual_ledger,_state(folder))
def closure_programmers(folder):
 """CHG-1028: the request's programmer assignment for the H_REPORT, only when
 some lot is or was Claude's (None otherwise: the report does not change)."""
 from pilot.orchestrator import programmer_assignment as pa
 request=folder.name
 if not pa.REQUEST.fullmatch(request):return None
 return pg37_evidence.closure_programmer_rows(request,pa.read_bytes(folder/pa.FILE))
def folder_report(request,rows,folder):
 """CHG-1043: the H_REPORT of a request folder, by the one shared function
 (pg37_evidence.closure_report) that T9 also verifies with."""
 from pilot.orchestrator import programmer_assignment as pa
 assignment=pa.read_bytes(folder/pa.FILE) if pa.REQUEST.fullmatch(request) else None
 return _cp37(lambda *args:pg37_evidence.closure_report(*args,render_report=render),
              request,rows,_state(folder),assignment)
def report_progress(root,request,lots,completed):
 """Reuse exact existing per-lot evidence. A foreign/malformed report is not
 permission to overwrite historical bytes, even on an open issue.
 """
 folder=storage_path("requests_root",root=root)/request
 target=folder/"H_REPORT.md"
 if target.is_symlink():raise ValueError("CP37_REPORT_SYMLINK")
 known={}
 missing=[]
 for lot in lots["lots"]:
  receipt=completed.get(lot["id"])
  if receipt is None:continue
  sha=receipt["merge_sha"]
  path=folder/"evidence"/(lot["id"]+"-"+sha[:12]+".json")
  if path.is_symlink() or path.parent.is_symlink():
   raise ValueError("CP37_EVIDENCE_SYMLINK")
  if not path.exists():
   missing.append(lot)
   continue
  row=validate_record(json.loads(path.read_text("utf-8")),request,lot["id"],sha)
  known[lot["id"]]=row
 existing=target.read_bytes() if target.exists() else None
 if existing is not None and existing!=folder_report(request,list(known.values()),folder).encode("utf-8"):
  raise ValueError("CP37_EXISTING_REPORT_UNRESOLVED")
 return folder,known,missing,existing is not None and not missing


def reconcile(source_run_id,*,root=ROOT,evidence_generator=generate,publisher=None,stale=None):
 head=chain_lots.check_main()
 if chain_lots.event_kind(source_run_id,head)!="TRAIN":
  return [{"status":"NOT_SUCCESSFUL_TRAIN"}]
 results=[]
 for request,lots,state,bindings in chain_lots.plans():
  try:
    try:
     current=request_state(request,chain_lots.lifecycle_api,root=root)
     if current!=OPEN:
      results.append({"request":request,"status":inactive_reason(current)});continue
    except RequestStateError:
     results.append({"request":request,"status":"REQUEST_STATE_UNRESOLVED"});continue
    history=chain_lots.first_parent_merges(request,root=root)
    completed=chain_lots.completed_lots(lots,bindings,history)
    if not completed:continue
    folder,known,missing,current=report_progress(root,request,lots,completed)
    if current:
     results.append({"request":request,"status":"REPORT_ALREADY_PRESENT"});continue
    # Keep historical bytes. Check their changed paths against the same
    # verified Train merge before including them in the aggregate.
    records=[]
    new=[]
    for lot in lots["lots"]:
     receipt=completed.get(lot["id"])
     if receipt is None:continue
     history_item=next((h for h in history if h[0]==receipt["merge_sha"]),None)
     if history_item is None:raise ValueError("CP37_MERGE_NOT_IN_HISTORY")
     changed=set(history_item[2])&set(lot["write_paths"])
     if lot["id"] in known:
      row=known[lot["id"]]
      if row.get("changed_paths")!=sorted(changed):
       raise ValueError("CP37_EXISTING_EVIDENCE_SCOPE_DRIFT")
      records.append(row)
      continue
     afile=folder/"analysis.json"
     if not afile.is_file() or afile.is_symlink():
      raise ValueError("CP37_ANALYSIS_MISSING_OR_SYMLINK")
     analysis=json.loads(afile.read_text("utf-8"))
     packet={"schema_version":"CP37_EVIDENCE_INPUTS_V1","lot_id":lot["id"],"producer_inputs":{},"requirement_links":[]}
     options={}
     status="BLOCKED_CP37_EVIDENCE_INPUTS_MISSING"
     if os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
      from pilot.orchestrator.pg06_baseline import historical_inputs,actions_archive
      from pilot.orchestrator.request_lifecycle import github_issue_api
      try:
       binding=historical_inputs(root,request,head,lot_id=lot["id"],merge_sha=receipt["merge_sha"],
                                 api=github_issue_api,archive_reader=actions_archive)
       if lot["id"] in binding["packets"]:
        packet=binding["packets"][lot["id"]]
        status=None
       else:
        status=binding.get("composition_reason",status)
       analysis=binding["analysis"]
       options={"historical_binding":binding}
      except (ValueError,RequestStateError,OSError,KeyError,TypeError,subprocess.SubprocessError):
       status="BLOCKED_CP37_HISTORICAL_INPUTS_UNRESOLVED"
     evidence=evidence_generator(root,request,lot,receipt["merge_sha"],changed,packet,analysis,**options)
     if status is not None:
      evidence["input_status"]=status
      evidence["complete"]=False
      evidence["evidence_sha256"]=digest({k:v for k,v in evidence.items() if k!="evidence_sha256"})
     validate_record(evidence,request,lot["id"],receipt["merge_sha"])
     records.append(evidence)
     new.append(evidence)
    if not records:continue
    branch=f"lf/evidence/{request}-{head[:12]}"
    old=(stale or {}).get(request)
    if ((not old and chain_lots.pending_draft(f"lf/evidence/{request}-"))
        or chain_lots.run("git","ls-remote","--heads","origin",branch)):
     results.append({"request":request,"status":"REPORT_DRAFT_ALREADY_PRESENT"});continue
    summary=folder_report(request,records,storage_path("requests_root",root=root)/request)
    if old:
     # CHG-0851: regenerate by content, not by base.
     wanted=report_files(root,request,new,summary)
     same=[d for d in old if draft_files(root,d["branch"],request)==wanted]
     if same:
      keep_current(same[0]["number"],head)
      results.append({"request":request,"status":"REPORT_DRAFT_CONTENT_CURRENT",
                      "draft_pr":same[0]["number"]});continue
    def prepare(work):
     require_open(request,chain_lots.lifecycle_api,root=root)
     paths=[]
     work_folder=storage_path("requests_root",root=work)/request
     for row in new:
      target=work_folder/"evidence"/(row["lot_id"]+"-"+row["merge_sha"][:12]+".json")
      if target.exists() or target.is_symlink():
       raise ValueError("CP37_EVIDENCE_ALREADY_PRESENT")
      target.parent.mkdir(parents=True,exist_ok=True)
      target.write_bytes(canonical(row)+b"\n")
      paths.append(target.relative_to(work).as_posix())
     target=work_folder/"H_REPORT.md"
     target.parent.mkdir(parents=True,exist_ok=True)
     target.write_text(summary,encoding="utf-8")
     paths.append(target.relative_to(work).as_posix())
     create=publisher or chain_lots.draft
     require_open(request,chain_lots.lifecycle_api,root=root)
     info=create(work,branch,request,paths,
       f"CP3.7 pinned source-only evidence for verified integration merges at {head}; no production authority",
       f"H_REPORT {request} PG06-PG14")
     return {"request":request,"status":"EVIDENCE_DRAFT_CREATED","lot_count":len(records),
             "all_candidates_complete":all(row["complete"] for row in records),**info}
    try:
     current=request_state(request,chain_lots.lifecycle_api,root=root)
     if current!=OPEN:
      results.append({"request":request,"status":inactive_reason(current)});continue
    except RequestStateError:
     results.append({"request":request,"status":"REQUEST_STATE_UNRESOLVED"});continue
    outcome=chain_lots.worktree(head,branch,prepare)
    if old and outcome.get("status")=="EVIDENCE_DRAFT_CREATED":
     outcome["superseded"]=replace_drafts(request,old,outcome,head)
    results.append(outcome)
  except (chain_lots.ChainBlocked,ValueError,OSError,KeyError,RuntimeError) as exc:
   raw=str(exc)
   code=raw if raw.startswith(("CP36_","CP37_")) and len(raw)<240 else "CP37_LOCAL_FAILURE"
   results.append({"request":request,"status":"BLOCKED","code":code})
 return results or [{"status":"NO_MERGED_LOTS_FOR_REPORT"}]

def sweep(*,root=ROOT):
 """R1: derive missing evidence from persisted plans/main merges, not an event."""
 from pilot.config.project_config import storage_path
 head=chain_lots.check_main()
 ready=[]
 blocked=[]
 stale={}
 for request,lots,state,bindings in chain_lots.plans():
  try:
   if request_state(request,chain_lots.lifecycle_api,root=root)!=OPEN:continue
   prefix=f"lf/evidence/{request}-"
   old=[]
   if chain_lots.pending_draft(prefix):
    # CHG-0851: a bot draft anchored to an older main is regenerated on the
    # current main and replaced only if its bytes change (reconcile). Retain
    # same-base or human-authored review branches without modification.
    old,kept=evidence_drafts(request,head)
    if kept or not old:continue
   history=chain_lots.first_parent_merges(request,root=root)
   completed=chain_lots.completed_lots(lots,bindings,history)
   current=bool(completed) and report_progress(root,request,lots,completed)[3]
   if old and (not completed or current):
    # Nothing to regenerate: retire the stale drafts by base, as before.
    chain_lots.close_stale_drafts(prefix,head[:12],request)
    continue
   if not completed:continue
   if not current:
    ready.append(request)
    if old:stale[request]=old
  except (RequestStateError,chain_lots.ChainBlocked,OSError,ValueError,KeyError) as exc:
   blocked.append({"request":request,"status":"BLOCKED",
                   "code":"R1_CP37_STATE_UNRESOLVED"})
 if not ready:return blocked or [{"status":"R1_CP37_NO_MISSING_EVIDENCE"}]
 history=chain_lots.api("actions/workflows/sandbox-train.yml/runs?per_page=100")
 count=history.get("total_count")
 if (type(count)is not int or count<0 or count>1000
     or not isinstance(history.get("workflow_runs"),list)
     or len(history["workflow_runs"])!=min(count,100)):
  raise ValueError("R1_CP37_TRAIN_HISTORY_INCOMPLETE")
 rows=list(history["workflow_runs"])
 for page in range(2,(count+99)//100+1):
  chunk=chain_lots.api(f"actions/workflows/sandbox-train.yml/runs?per_page=100&page={page}")
  values=chunk.get("workflow_runs")
  if (chunk.get("total_count")!=count or not isinstance(values,list)
      or len(values)!=min(100,count-len(rows))):
   raise ValueError("R1_CP37_TRAIN_HISTORY_INCOMPLETE")
  rows.extend(values)
 for row in sorted(rows,key=lambda item:item.get("id",0),reverse=True):
  if not isinstance(row,dict) or type(row.get("id")) is not int:continue
  if (row.get("status")!="completed" or row.get("conclusion")!="success"
      or (row.get("path") or "").split("@")[0]!=".github/workflows/sandbox-train.yml"
      or (row.get("repository") or {}).get("full_name")!=chain_lots.REPO):continue
  try:
   if chain_lots.event_kind(row["id"],head)=="TRAIN":
    return blocked+reconcile(row["id"],root=root,**({"stale":stale} if stale else {}))
  except (chain_lots.ChainBlocked,ValueError,KeyError):
   continue
 raise ValueError("R1_CP37_SOURCE_UNAVAILABLE")


def wake(*,root=ROOT):
 """CHG-0851: the CP3.6 sweep wakes the CP3.7 sweep (content refresh) when an
 open request has a bot H_REPORT draft on an older main. One dispatch per
 main: the dispatched run is named after the main commit, so a later CP3.6
 sweep on the same main sees it and does not dispatch again. The schedule
 stays as a fallback."""
 head=chain_lots.check_main()
 rows=json.loads(chain_lots.run("gh","pr","list","--repo",chain_lots.REPO,"--state","open",
                                "--limit","100","--json","number,headRefName,author"))
 if not isinstance(rows,list):raise ValueError("CP37_PENDING_DRAFT_LIST_INVALID")
 requests=set()
 for item in rows:
  if not isinstance(item,dict):continue
  ref=str(item.get("headRefName",""))
  login=str((item.get("author") or {}).get("login",""))
  parts=ref[len("lf/evidence/"):].rsplit("-",1) if ref.startswith("lf/evidence/") else []
  if len(parts)==2 and parts[1]!=head[:12] and login in BOT_LOGINS:
   requests.add(parts[0])
 stale=[]
 for request in sorted(requests):
  try:
   if request_state(request,chain_lots.lifecycle_api,root=root)==OPEN:stale.append(request)
  except RequestStateError:
   continue
 if not stale:return {"status":"CP37_WAKE_NOTHING_STALE"}
 title=f"CP3.7 sweep {head}"
 runs=json.loads(chain_lots.run("gh","api",
  f"repos/{chain_lots.REPO}/actions/workflows/pg37-evidence.yml/runs?event=workflow_dispatch&per_page=50"))
 if not isinstance(runs,dict) or not isinstance(runs.get("workflow_runs"),list):
  raise ValueError("CP37_WAKE_RUNS_INVALID")
 if any(isinstance(r,dict) and r.get("display_title")==title for r in runs["workflow_runs"]):
  return {"status":"CP37_WAKE_ALREADY_DISPATCHED","requests":stale}
 chain_lots.run("gh","workflow","run","pg37-evidence.yml","--repo",chain_lots.REPO,"--ref","main",
                "-f","sweep=true")
 return {"status":"CP37_WAKE_DISPATCHED","requests":stale}


def main():
 p=argparse.ArgumentParser();p.add_argument("--source-run-id",type=int);p.add_argument("--sweep",action="store_true")
 p.add_argument("--wake",action="store_true")
 args=p.parse_args()
 if args.wake:
  if (args.sweep or args.source_run_id is not None
      or os.environ.get("GITHUB_REPOSITORY")!=chain_lots.REPO or not os.environ.get("GH_TOKEN")):
   raise SystemExit("CP37_TRUSTED_CONTEXT_REQUIRED")
  try:
   print(json.dumps(wake(),sort_keys=True))
  except (chain_lots.ChainBlocked,ValueError,KeyError,OSError) as exc:
   raise SystemExit("CP37_WAKE_BLOCKED:"+str(exc)) from exc
  return
 if (args.sweep==(args.source_run_id is not None)
     or (args.source_run_id is not None and args.source_run_id<=0)
     or os.environ.get("GITHUB_REPOSITORY")!=chain_lots.REPO
     or not os.environ.get("GH_TOKEN")):
  raise SystemExit("CP37_TRUSTED_CONTEXT_REQUIRED")
 try:
  if args.sweep:
   from pilot.orchestrator import sweep_api_budget as budget
   with budget.session(), budget.phase("PG37"):
    result=sweep()
  else:
   result=reconcile(args.source_run_id)
 except (chain_lots.ChainBlocked,ValueError,KeyError,OSError) as exc:
  raise SystemExit("R1_CP37_SWEEP_BLOCKED:"+str(exc)) from exc
 print(json.dumps(result,sort_keys=True))
if __name__=="__main__":main()
