#!/usr/bin/env python3
"""CP3.7: original pinned candidates + local tests; never grant production authority."""
from __future__ import annotations
import contextlib,hashlib,importlib,io,json,re,subprocess,sys
from pathlib import Path

PIN=Path(__file__).resolve().parents[1]/"lf_producers_pinned"
STAGES={
 "PG-06":("pg06_preflight_candidate","pg06_c1_currentness_reuse_candidate_v1","prepare_pg06_c1",("pg05_exit","pg01_currentness_binding")),
 "PG-08":("pg08_build_candidate","pg08_c1_build_compilation_candidate_v1","prepare_pg08_c1",("pg07_c6","build_observations")),
 "PG-09":("pg09_iteration_candidate","pg09_c1_iteration_cost_governor_candidate_v2","prepare_pg09_c1",("pg07_c1","pg07_c5","budget_policy","usage_observations","native_execution_evidence")),
 "PG-10":("pg10_conflict_candidate","pg10_c1_conflict_inventory_candidate_v1","prepare_pg10_c1",("pg07_c5","pg09_c4","conflict_observations")),
 "PG-11":("pg11_integrity_candidate","pg11_c4_diff_requirement_batch_trace_candidate_v2","prepare_pg11_c4",("pg11_c1","pg11_c2","pg11_c3","declared_diff","authorized_scope","trace_observations")),
 "PG-12":("pg12_identity_candidate","pg12_disposable_postgres_readback_v2","persist_readback",("pg12_c4",)),
 "PG-13":("pg13_freeze_candidate","pg13_disposable_git_mutation_test_v1","main",()),
 "PG-14":("pg14_testing_handoff_candidate","pg14_local_testing_receiver_v2","simulate_testing_receiver",("pg14_bridge","pg14_c1","pg14_c2","pg14_c3","request_payload"))
}
REQ=re.compile(r"REQ-[A-Z0-9-]+\Z")
SHA=re.compile(r"[a-f0-9]{40}\Z")
def canonical(v):
 return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def digest(v): return hashlib.sha256(canonical(v)).hexdigest()
def pinned(stage):
 directory,module,_,_=STAGES[stage]
 return pinned_module(directory,module)
def pinned_module(directory,module):
 path=(PIN/directory/"tools").resolve()
 if not path.is_dir():raise ValueError("CP37_PINNED_PRODUCER_MISSING")
 if str(path) not in sys.path:sys.path.insert(0,str(path))
 loaded=importlib.import_module(module)
 if Path(loaded.__file__).resolve()!=path/(module+".py"):raise ValueError("CP37_PINNED_MODULE_REDIRECT")
 return loaded
# CHG-0863: the pinned PG-13 producer prints the commit and tag object SHAs of
# a disposable git repository it creates on every run; they depend on the clock,
# so they made the evidence differ on every run. Only those two values are
# replaced before hashing; each must appear exactly once as 40 hex, otherwise
# the stage fails closed. The producer and its other lines are unchanged.
PG13_DISPOSABLE_LINES=("PG13_C3_FROZEN_COMMIT_SHA","PG13_C3_FROZEN_TAG_OBJECT_SHA")
def pg13_stable_stdout(raw):
 lines=raw.split("\n")
 for name in PG13_DISPOSABLE_LINES:
  hits=[i for i,line in enumerate(lines) if line.startswith(name+"=")]
  if len(hits)!=1 or not SHA.fullmatch(lines[hits[0]][len(name)+1:]):
   raise ValueError("CP37_PG13_DISPOSABLE_SHA_INVALID")
  lines[hits[0]]=name+"=DISPOSABLE"
 return "\n".join(lines)
def run_stage(stage,packet):
 """Invokes original pinned producer with its exact named parameters."""
 module=pinned(stage)
 method=getattr(module,STAGES[stage][2])
 if stage=="PG-13":
  stream=io.StringIO()
  with contextlib.redirect_stdout(stream):method()
  raw=stream.getvalue()
  if raw.count("_BLOCK=PASS")!=5 or "PG13_C3_PRODUCTION_FREEZE_VERIFIED=FALSE" not in raw:
   raise ValueError("CP37_LOCAL_FREEZE_ATTACK_INCOMPLETE")
  return {"local_git_attacks":5,"stdout_sha256":hashlib.sha256(pg13_stable_stdout(raw).encode()).hexdigest(),
          "stdout_normalized":list(PG13_DISPOSABLE_LINES),"production_freeze_verified":False}
 names=STAGES[stage][3]
 data=packet.get("producer_inputs",{}).get(stage)
 if not isinstance(data,dict) or any(key not in data for key in names):
  raise ValueError("CP37_PINNED_INPUTS_MISSING")
 if stage=="PG-06" and set(data)==set(names)|{"toolchain_catalog","environment_observations","a7_material_front_coverage","solution_reversibility_plans","baseline_observations"}:
  # Reuse the exact pinned C1-C4 chain; observations are supplied, never fabricated.
  directory=STAGES[stage][0]
  upstream=data["pg05_exit"]
  c1=method(pg05_exit=upstream,pg01_currentness_binding=data["pg01_currentness_binding"])
  c2=pinned_module(directory,"pg06_c2_toolchain_environment_candidate_v1").prepare_pg06_c2(pg05_exit=upstream,pg06_c1=c1,toolchain_catalog=data["toolchain_catalog"],environment_observations=data["environment_observations"])
  c3=pinned_module(directory,"pg06_c3_reversibility_plan_candidate_v1").prepare_pg06_c3(pg05_exit=upstream,pg06_c1=c1,pg06_c2=c2,a7_material_front_coverage=data["a7_material_front_coverage"],solution_reversibility_plans=data["solution_reversibility_plans"])
  c4=pinned_module(directory,"pg06_c4_baseline_capture_candidate_v1").prepare_pg06_c4(pg05_exit=upstream,pg06_c1=c1,pg06_c2=c2,pg06_c3=c3,baseline_observations=data["baseline_observations"])
  if any(x.get("production_authority") is not False or x.get("handoff_allowed") is not False for x in (c1,c2,c3,c4)):
   raise ValueError("CP37_PINNED_OUTPUT_AUTHORITY_INVALID")
  return {"currentness_candidate":c1,"baseline_candidate":c4,"production_authority":False,"handoff_allowed":False}
 if set(data)!=set(names):raise ValueError("CP37_PINNED_INPUTS_SHAPE_DRIFT")
 if stage=="PG-12":
  with contextlib.redirect_stdout(io.StringIO()) as stream:
   sha=method(data["pg12_c4"])
  return {"local_postgres_sha256":sha,"stdout_sha256":hashlib.sha256(stream.getvalue().encode()).hexdigest(),"production_persisted":False}
 result=method(**data)
 if not isinstance(result,dict) or result.get("production_authority") is not False:
  raise ValueError("CP37_PINNED_OUTPUT_AUTHORITY_INVALID")
 if stage=="PG-14":
  if result.get("testing_real_invoked") is not False or result.get("local_fixture_only") is not True:
   raise ValueError("CP37_TESTING_RECEIVER_NOT_LOCAL")
 else:
  if result.get("handoff_allowed") is not False:
   raise ValueError("CP37_PINNED_OUTPUT_HANDOFF_UNSAFE")
 return result
def trace_requirements(analysis,packet,paths):
 rows=analysis.get("requirements")
 if not isinstance(rows,list) or not rows:raise ValueError("CP37_REQUIREMENTS_MISSING")
 ids=[x.get("requirement_id") for x in rows if isinstance(x,dict)]
 if len(ids)!=len(rows) or len(ids)!=len(set(ids)) or not all(isinstance(x,str) and REQ.fullmatch(x) for x in ids):
  raise ValueError("CP37_REQUIREMENTS_INVALID")
 links=packet.get("requirement_links")
 if not isinstance(links,list) or not links:raise ValueError("CP37_REQUIREMENT_LINKS_MISSING")
 matched=set()
 result=[]
 for item in links:
  if not isinstance(item,dict) or set(item)!={"path","requirement_ids","evidence_ref"}:
   raise ValueError("CP37_LINK_INVALID")
  p,refs,e=item["path"],item["requirement_ids"],item["evidence_ref"]
  if p not in paths or not isinstance(refs,list) or not refs or len(refs)!=len(set(refs)):
   raise ValueError("CP37_REQUIREMENT_SCOPE_INVALID")
  if not set(refs).issubset(ids) or not isinstance(e,str) or not e.strip():
   raise ValueError("CP37_UNKNOWN_REQUIREMENT_OR_EVIDENCE")
  matched.add(p)
  result.append({"path":p,"requirement_ids":sorted(refs),"evidence_ref":e,"source_verified":False})
 if matched!=set(paths):raise ValueError("CP37_ORPHAN_DIFF_PATH")
 return {"requirements_from_analysis":ids,"links":sorted(result,key=lambda x:x["path"]),"trace_candidate_only":True,"requirements_approved":False}
def build_lint(root,area):
 import sys as _s
 _s.path.insert(0,str(Path(__file__).resolve().parents[2]))
 from pilot.config import project_config as _project
 pom=_project.area_component("BACKEND","maven")["build_file"] if area=="BACKEND" else None
 commands={
 "BACKEND":[(["mvn","-B","-q","-f",pom,"spotless:check"],"palantir"),(["mvn","-B","-q","-f",pom,"test"],"maven-test")],
 "FRONTEND":[(["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-lint"],"next-lint"),(["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-build"],"next-build")],
 "DATA":[(["python3","standards/tools/stack_checks.py","run","--set","postgres-flyway","--check-id","db-catalog-files"],"db-catalog")]}
 if area not in commands:raise ValueError("CP37_AREA_UNKNOWN")
 out=[]
 for argv,label in commands[area]:
  try:
   p=subprocess.run(argv,cwd=root,capture_output=True,timeout=180)
   out.append({"check":label,"command":argv,"result":"PASS" if p.returncode==0 else "FAIL","exit_code":p.returncode,"stdout_sha256":hashlib.sha256(p.stdout).hexdigest(),"stderr_sha256":hashlib.sha256(p.stderr).hexdigest()})
  except (OSError,subprocess.TimeoutExpired):
   out.append({"check":label,"command":argv,"result":"BLOCKED","reason_code":"CP37_TOOLCHAIN_UNAVAILABLE"})
 return out
def generate(root,request,lot,merge_sha,changed,packet,analysis,*,build_runner=build_lint,stage_runner=run_stage,
             baseline_receipts=(),baseline_lots=(),pg05_source=None,historical_binding=None):
 if not SHA.fullmatch(merge_sha) or not isinstance(packet,dict):
  raise ValueError("CP37_BAD_MERGE_OR_PACKET")
 if packet.get("schema_version")!="CP37_EVIDENCE_INPUTS_V1" or packet.get("lot_id")!=lot["id"]:
  raise ValueError("CP37_INPUT_LOT_MISMATCH")
 if not changed or not set(changed).issubset(lot["write_paths"]):
  raise ValueError("CP37_DIFF_OUT_OF_SCOPE")
 if analysis.get("production_authority") is not False:
  raise ValueError("CP37_ANALYSIS_AUTHORITY_INVALID")
 report={"schema_version":"CP37_LOT_EVIDENCE_V1","request_id":request,"lot_id":lot["id"],"merge_sha":merge_sha,"changed_paths":sorted(changed),"analysis_sha256":digest(analysis),"packet_sha256":digest(packet),"production_authority":False,"handoff_allowed":False,"requirements":None,"stages":{}}
 try:report["requirements"]=trace_requirements(analysis,packet,changed)
 except ValueError as e:report["requirements"]={"status":"BLOCKED","reason_code":str(e)}
 pg06_packet=packet
 if historical_binding is not None:
  from pilot.orchestrator.pg06_baseline import historical_projection
  pg06_packet,readback=historical_projection(historical_binding,lot)
  report["pg06_plan_binding"]=readback
 elif baseline_receipts:
  from pilot.orchestrator.pg06_baseline import packet_with_observations
  pg06_packet=packet_with_observations(packet,baseline_lots,pg05_source,baseline_receipts)
 for stage in ["PG-06","PG-07","PG-08","PG-09","PG-10","PG-11","PG-12","PG-13","PG-14"]:
  try:
   if stage=="PG-07":
    value={"native_worker_reinvoked":False,"integration_merge_sha":merge_sha,"source":"CP35_VERIFIED_MERGE"}
    status="OBSERVED_MERGE_ONLY"
   elif stage=="PG-08":
    checks=build_runner(root,lot["area"])
    if not checks or any(row["result"]!="PASS" for row in checks):raise ValueError("CP37_BUILD_LINT_NOT_PASS")
    value={"observed_build_lint":checks}
    try:
     value["pinned_candidate"]=stage_runner(stage,packet)
     status="LOCAL_CHECKS_PASS_SOURCE_CANDIDATE"
    except ValueError as e:
     value["pinned_input_blocker"]=str(e);status="LOCAL_CHECKS_PASS_PINNED_INPUT_BLOCKED"
   else:
    if stage=="PG-06" and pg06_packet is None:
     raise ValueError("CP37_PG06_ORIGINAL_INPUTS_UNATTESTED")
    if stage=="PG-11" and report["requirements"].get("status")=="BLOCKED":
     raise ValueError("CP37_REQUIREMENT_TRACE_BLOCKED")
    value=stage_runner(stage,pg06_packet if stage=="PG-06" else packet)
    status="LOCAL_TEST_PASS_ONLY" if stage in ("PG-12","PG-13","PG-14") else "PINNED_SOURCE_CANDIDATE_ONLY"
    if stage=="PG-14" and value.get("verdict")!="ACCEPT":
     raise ValueError("CP37_LOCAL_RECEIVER_BLOCKED")
   report["stages"][stage]={"status":status,"evidence_sha256":digest(value),"evidence":value,"production_authority":False}
  except (ValueError,AssertionError,OSError,KeyError,subprocess.TimeoutExpired) as e:
   report["stages"][stage]={"status":"BLOCKED","reason_code":str(e).splitlines()[0][:160],"production_authority":False}
 if historical_binding is not None:
  baseline_receipts=historical_binding.get("s1_receipts",[])
 if baseline_receipts:
  from pilot.orchestrator.pg06_baseline import candidate_receipt_match, lot_receipts
  command_receipts=(readback["command_receipts"] if historical_binding is not None else lot_receipts(lot,baseline_receipts))
  if command_receipts:
   candidate=report["stages"]["PG-06"].get("evidence",{}).get("baseline_candidate")
   report["pg06_command_readback"]={
    "command_receipts":command_receipts,
    "candidate_corroborated":candidate_receipt_match(candidate,lot,baseline_receipts),
    "production_authority":False}
 report["complete"]=all(x["status"] not in ("BLOCKED","LOCAL_CHECKS_PASS_PINNED_INPUT_BLOCKED") for x in report["stages"].values()) and report["requirements"].get("status")!="BLOCKED"
 report["evidence_sha256"]=digest(report)
 return report
def validate_record(row,request,lot_id,merge_sha):
 """Check the existing CP3.7 evidence envelope, not the outcome of a PG."""
 if (not isinstance(row,dict) or row.get("schema_version")!="CP37_LOT_EVIDENCE_V1"
     or row.get("request_id")!=request or row.get("lot_id")!=lot_id
     or row.get("merge_sha")!=merge_sha or not SHA.fullmatch(merge_sha)
     or row.get("production_authority") is not False or row.get("handoff_allowed") is not False
     or type(row.get("complete")) is not bool or not isinstance(row.get("requirements"),dict)
     or not isinstance(row.get("stages"),dict)
     or set(row["stages"])!=set(STAGES)|{"PG-07"}
     or any(not isinstance(x,dict) or x.get("production_authority") is not False
            or not isinstance(x.get("status"),str) for x in row["stages"].values())
     or row.get("evidence_sha256")!=digest({k:v for k,v in row.items() if k!="evidence_sha256"})):
  raise ValueError("CP37_EVIDENCE_INVALID")
 return row


def render_ledger(ledger):
 """CHG-0911 (rule ledger, cut 3): the closure ledger CHAIN_COMPLETE keeps in
 state.json, rule by rule. Only new requests carry one; without it the
 report is byte for byte the one it always was."""
 lines=["## Libro de reglas","",f"Versión: `{ledger['schema_version']}`. Reglas pendientes al cierre: "+(", ".join("`"+c+"`" for c in ledger["closure_pending"]) or "ninguna")+".","","| Regla | Estado | Lotes | Examen | Pendiente |","|---|---|---|---|---|"]
 for r in ledger["rules"]:
  exams=", ".join(f"{lot}: `{task}`" for lot,task in sorted(r["exams"].items())) or "-"
  lines.append(f"| {r['rule_code']} | {r['state']} | {', '.join(r['lots']) or '-'} | {exams} | {'; '.join(r['pending']) or '-'} |")
 lines+=["","Reglas no examinables (foco de la auditoría): "+("; ".join(f"`{f['requirement_id']}` ({f['reason']}, {f['lot']})" for f in ledger["audit_focus"]) or "ninguna")+".",""]
 if "inherited_defects" in ledger:  # CHG-1240: only a request that inherited audit defects
  from pilot.orchestrator.inherited_closure import report_lines
  lines+=report_lines(ledger["inherited_defects"])
 return lines
def render_programmers(programmers):
 """CHG-1028: who programmed each lot, only when the owner assigned some lot
 to Claude; without it the report is byte for byte the one it always was."""
 lines=["## Programador por lote","","Sin fila: GPT (`GPT_NATIVE`), el programador por defecto. Asignación del owner en `programmer_assignment.json`.","","| Tarea | Lote | Programador | Desde | Cambios |","|---|---|---|---|---|"]
 for task,row in sorted(programmers["tasks"].items()):
  changes="; ".join(f"{c['at']} {c['from']}→{c['to']} ({c['requested_by']})" for c in programmers["history"].get(task,[])) or "-"
  lines.append(f"| `{task}` | {row['lot_id']} | {'Claude' if row['programmer']=='claude' else 'GPT'} | {row['since']} | {changes} |")
 lines.append("")
 return lines
ASSIGNMENT_FILE="programmer_assignment.json"
def closure_rule_ledger(state):
 """CHG-0911: the closure rule ledger CHAIN_COMPLETE stored in state.json, or None."""
 from pilot.orchestrator.rule_ledger import valid_snapshot
 ledger=(state or {}).get("rule_ledger")
 if ledger is not None and not valid_snapshot(ledger):raise ValueError("REPORT_RULE_LEDGER_INVALID")
 return ledger
def closure_visual_ledger(state):
 """CHG-1007: the closure visual ledger stored in state.json, or None."""
 from pilot.ux.visual_closure import from_state
 try:return from_state(state or None)
 except ValueError:raise ValueError("REPORT_VISUAL_LEDGER_INVALID") from None
def closure_programmer_rows(request,raw):
 """CHG-1028: the request's programmer assignment (raw bytes of
 programmer_assignment.json, None when absent), only when some lot is or was
 Claude's; None otherwise, so the report does not change."""
 from pilot.orchestrator import programmer_assignment as pa
 if not isinstance(request,str) or not pa.REQUEST.fullmatch(request):return None
 value=pa.parse(raw,request)
 if value is None or not pa.any_claude(request,value=value):return None
 return {"tasks":value["tasks"],"history":pa.history_by_task(request,value=value)}
def closure_report(request,rows,state,assignment,*,render_report=None):
 """CHG-1043: the one way to produce a request's H_REPORT from its evidence
 rows, its state.json (dict, None when absent) and the raw bytes of its
 programmer_assignment.json (None when absent). CP3.7 (publish and existing
 check), CP3.6 (closure and empty terminal report) and T9 (verified_report)
 all call it, so the report they write and the one T9 verifies cannot drift
 apart again (req-1426: T9 rendered it without the programmers)."""
 # render_report: only CP3.7 passes its module's render, the seam its tests
 # replace; the inputs are always these three.
 return (render_report or render)(request,rows,closure_rule_ledger(state),closure_visual_ledger(state),
                                  closure_programmer_rows(request,assignment))
def render(request,rows,ledger=None,visual=None,programmers=None):
 lines=[f"# H_REPORT — {request}","","Evidencia candidata sin autoridad productiva ni admisión real de Testing.","","| Lote | Merge | Etapas | Estado |","|---|---|---|---|"]
 for r in rows:
  blocked=sum(x["status"]=="BLOCKED" for x in r["stages"].values())
  lines.append(f"| {r['lot_id']} | `{r['merge_sha']}` | {len(r['stages'])} ({blocked} bloqueadas) | {'CANDIDATE_ONLY' if r['complete'] else 'BLOCKED_EVIDENCE_INCOMPLETE'} |")
 if not rows: lines.append("| — | — | 0 | SIN_LOTES_INTEGRADOS |")
 lines+=["","## Evidencia por lote",""]
 for r in rows:
  lines += [f"### {r['lot_id']}",f"Huella: `{r['evidence_sha256']}`","Requisitos A9: "+(", ".join("`"+x+"`" for x in r["requirements"].get("requirements_from_analysis",[])) or "SIN_TRAZA_VERIFICABLE"),"","| Etapa | Estado | Código |","|---|---|---|"]
  for stage,e in sorted(r["stages"].items()):
   lines.append(f"| {stage} | {e['status']} | {e.get('reason_code','sin autoridad')} |")
  if "pg06_plan_binding" in r:
   bound=r["pg06_plan_binding"]
   lines.append("S0 / H / S1: " + " / ".join(str(bound[key]) for key in ("s0","h","s1")))
   lines.append("PG06: "+bound["composition_status"]+"; "+", ".join(bound["missing"]))
   lines.append("Captura de archivos tracked; hashes de streams no son firmas independientes.")
  if "pg06_command_readback" in r:
   readback=r["pg06_command_readback"]
   lines.append("Recibos de comandos del baseline: " +
                ("C4 corroborado externamente; sin autoridad" if readback["candidate_corroborated"]
                 else "lectura parcial; C4 no corroborado"))
   for receipt in readback["command_receipts"]:
    lines.append(f"- {receipt['kind']} {receipt['result']} — exit {receipt['exit_code']} · `{receipt['head_sha']}` · {receipt['receipt_ref']}")
  lines.append("")
 if ledger is not None:
  lines+=render_ledger(ledger)
 if visual is not None:
  # CHG-1007: the closure visual ledger (screens with a prototype only).
  from pilot.ux.visual_closure import render_lines
  lines+=render_lines(visual)
 if programmers is not None:
  lines+=render_programmers(programmers)
 lines+=["## Límites","", "No se ejecutan oráculos ocultos, Supabase productivo ni Testing real. La ausencia de entradas originales permanece BLOCKED.", ""]
 return "\n".join(lines)
