#!/usr/bin/env python3
"""CP3.3 — candidate-only PG-02→PG-05 orchestration with pinned LF producers.

Only adapters/project-specific *synthetic* inputs live here. Semantics of
classification, strategy, partition, DoD, review, binding, area overlay,
selector and currentness are always executed in their pinned producers.
No authority/Worker invocation, fake model reply, Supabase or private exams.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import subprocess
from pathlib import Path
from pilot.config.project_config import storage_path
import re
import sys

from intake import IntakeBlocked, canonical, validate, ROOT

PINNED = ROOT / "pilot/lf_producers_pinned"
# The real pinned modules are not Python packages. Keep their original import
# signatures; do not edit their source, use test fixtures as producer outputs,
# or substitute an equivalent local implementation.
PATHS = [
    "pg02", "pg03_strategy_candidate",
    "pg04_semantic_partition_candidate/tools",
    "pg05_target_binding_candidate/tools",
    "selector_experimental/integration",
    "selector_experimental/tests",
]
for folder in PATHS:
    absolute = str(PINNED / folder)
    if absolute not in sys.path:
        sys.path.insert(0, absolute)

from pg02_classification_outcome_v1 import classify_with_outcome
from pg03_strategy_v1 import prepare_strategy
from pg04_semantic_partition_candidate_v1 import partition_by_semantic_outcome
from pg04_c7_coverage_dossier_v1 import build_coverage_dossier
from pg04_definition_of_done_candidate_v1 import prepare_dod
from pg04_independent_review_request_v1 import prepare_partition_review_request
from pg04_pg05_exit_candidate_v1 import assemble_pg04_exit_candidate
from pg05_c1_target_binding_preflight_v1 import prepare_pg05_c1
from pg05_c2_write_scope_candidate_v1 import prepare_pg05_c2
from pg05_c3_collision_lock_plan_candidate_v1 import prepare_pg05_c3
from pg05_c4_write_boundary_preflight_v1 import prepare_pg05_c4
from pg05_c5_independent_assurance_request_v1 import prepare_pg05_assurance_request
from pg05_pg06_exit_candidate_v1 import assemble_pg05_pg06_candidate
from pg05_profile_assignment_bridge_v1 import (
    declare_pg04_areas, pg04_area_lot, assign_pg05, pg06_currentness)
from test_experimental import call, lit
from test_parity import sql_json

SHA40 = re.compile(r"[0-9a-f]{40}\Z")
AREAS = {"DATA", "BACKEND", "FRONTEND"}
KIND = {"DATA":"CP33_DATA", "BACKEND":"CP33_BACKEND", "FRONTEND":"CP33_FRONTEND"}
DOMAIN = {"DATA":"STD-DATA", "BACKEND":"STD-BE", "FRONTEND":"STD-FE"}
WORK = "CP33"
POLICY_PATH = PINNED / "wave1_boundary_contracts/programming_solution_partition_contract_v1.json"


class PlanningBlocked(ValueError):
    pass


def blocked(reason):
    raise PlanningBlocked(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True,
                                    ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def topo(lots):
    """Only DAG ordering and safety belong to the orchestrator, not partitioning."""
    ids = [lot["id"] for lot in lots]
    if len(set(ids)) != len(ids):
        blocked("LOTES_DUPLICADOS")
    by_id = {lot["id"]: lot for lot in lots}
    result, active, done = [], set(), set()
    def visit(sid):
        if sid in active:
            blocked("LOTES_CICLO")
        if sid in done:
            return
        if sid not in by_id:
            blocked("LOTES_DEPENDENCIA_DESCONOCIDA")
        active.add(sid)
        for dep in sorted(by_id[sid]["depends_on"]):
            visit(dep)
        active.remove(sid)
        done.add(sid)
        result.append(by_id[sid])
    for sid in sorted(ids):
        visit(sid)
    return result


def _reference_views_fit(package, atom) -> bool:
    """CHG-1024: a FRONTEND atom may carry, besides its six files, the
    reference views (PROVISIONAL pages) its own rules declare."""
    if atom.get("area") != "FRONTEND":
        return False
    from pilot.orchestrator import frontend_routes
    try:
        provisional = frontend_routes.provisional_pages(package, atom.get("requirement_ids") or [])
    except frontend_routes.RouteBlocked:
        return False
    if frontend_routes.write_scope_fits(atom["paths"], provisional):
        return True
    # CHG-1078: a reference view of another rule of the ficha that the
    # technical profile changed (provisional_refresh) also rides with it.
    from pilot.orchestrator import provisional_refresh
    try:
        views = {row["path"] for row in provisional_refresh.reference_pages(package)}
    except (provisional_refresh.RefreshBlocked, frontend_routes.RouteBlocked):
        return False
    return frontend_routes.write_scope_fits(atom["paths"], provisional | views)


def _inputs(package, fixture):
    if (not isinstance(fixture, dict) or
            fixture.get("schema_version") not in ("CP33_SIMULATED_INPUTS_V1", "T1_ATOMIZED_INPUTS_V1") or
            fixture.get("simulation_only") is not True):
        blocked("LOTES_FIXTURE_INVALIDA")
    if package.get("analysis_mode") != "SIMULATED_ANALYSIS":
        blocked("LOTES_ANALYSIS_NOT_SIMULATED")
    rows = fixture.get("atoms")
    binding = fixture.get("target_binding")
    generated = fixture.get("schema_version") == "T1_ATOMIZED_INPUTS_V1"
    prefs = fixture.get("profile_choices")
    if (not isinstance(rows, list) or not rows or not isinstance(binding, dict)
            or (not generated and not isinstance(prefs, dict))
            or not isinstance(fixture.get("project_ref"), str)):
        blocked("LOTES_FIXTURE_INVALIDA")
    if (not SHA40.fullmatch(binding.get("base_head_sha","")) or
            not isinstance(binding.get("repo_full_name"),str) or "/" not in binding["repo_full_name"] or
            not isinstance(binding.get("target_binding_ref"),str)):
        blocked("LOTES_TARGET_INVALIDO")
    scopes = {s["scope_id"]:s for s in package["scope_proposals"]}
    front_by_id = {f["front_id"]:f for f in package["material_fronts"]}
    requirements = package["requirements"]
    req_by_scope = {}
    for r in requirements:
        req_by_scope.setdefault(r["scope_id"], []).append(r)
    if len({x.get("atom_id") for x in rows}) != len(rows):
        blocked("LOTES_ATOMO_DUPLICADO")
    referenced = set()
    for a in rows:
        if (not isinstance(a,dict) or
            not {"atom_id","scope_id","front_id","area","paths","depends_on",
                 "outcome_id","business_outcome"}.issubset(a)):
            blocked("LOTES_FIXTURE_INVALIDA")
        sid=a["scope_id"]
        if sid not in scopes or a["front_id"] not in front_by_id:
            blocked("LOTES_SCOPE_SIN_ANALISIS")
        if a["front_id"] not in scopes[sid].get("material_front_refs",[]) or (
                sid not in front_by_id[a["front_id"]].get("scope_ids",[])):
            blocked("LOTES_FRENTE_SIN_TRAZABILIDAD")
        if not req_by_scope.get(sid):
            blocked("LOTES_FRENTE_SIN_REQUISITOS")
        if scopes[sid].get("readiness_candidate") != "READY_CANDIDATE":
            blocked("LOTES_ANALISIS_NO_LISTO")
        if a["area"] not in AREAS or not isinstance(a["paths"],list) or not a["paths"]:
            blocked("LOTE_MULTIAREA")
        if not isinstance(a["depends_on"],list):
            blocked("LOTES_FIXTURE_INVALIDA")
        if sid in referenced and not generated:
            blocked("LOTES_SCOPE_DUPLICADO")
        referenced.add(sid)
        if generated and len(a["paths"]) > 6 and not _reference_views_fit(package, a):
            blocked("ATOM_WRITE_SCOPE_EXCEEDS_SIX")
    if set(scopes)!=referenced:
        blocked("LOTES_COBERTURA_INCOMPLETA")
    if not generated and not set(prefs).issuperset({a["area"] for a in rows}):
        blocked("SELECTOR_REQUIERE_DECISION")
    return sorted(rows,key=lambda x:x["atom_id"])


def _source_inputs(package, rows, fixture, request_sha, state):
    # Exact A9→PG02 candidate snapshot projection; never PG-01 attestation.
    scopes = {s["scope_id"]:s for s in package["scope_proposals"]}
    by_front = {f["front_id"]:f for f in package["material_fronts"]}
    matrix,fronts = [],[]
    owner = fixture.get("owner_area_decision")
    if fixture.get("schema_version") == "T1_ATOMIZED_INPUTS_V1":
        by_atom_front = {a["front_id"]: a for a in rows}
        for sid, scope in sorted(scopes.items()):
            for fid in sorted(scope["material_front_refs"]):
                f = by_front[fid]
                atom = by_atom_front.get(fid)
                if atom is None or atom["scope_id"] != sid:
                    blocked("ATOM_FRONT_COVERAGE_INVALID")
                fronts.append({"front_id": fid, "front_kind": KIND[atom["area"]],
                               "status": f["obligation_mode"], "closure": f["closure"],
                               "scope_refs": [sid]})
                matrix.append({"scope_id": sid, "front_id": fid,
                               "front_status": f["obligation_mode"],
                               "front_closure": f["closure"],
                               "effect_on_scope": "PRESERVE" if f["closure"]=="CLOSED" else "BLOCKS"})
    elif owner is not None:
        # F5.1: preserve the entire A7 scope-front incidence matrix under an
        # explicit sandbox owner decision. The old synthetic fixture path
        # below stays unchanged. This never confers PG-01 authority.
        if (not isinstance(owner, dict) or
                owner.get("schema_version") != "F51_OWNER_AREA_DECISION_SANDBOX_V1" or
                owner.get("decision_type") != "OWNER_DECISION_SANDBOX" or
                owner.get("simulation_only") is not True or
                owner.get("production_authority") is not False or
                owner.get("area") != "BACKEND" or
                len(rows) != 1 or rows[0]["area"] != "BACKEND" or
                len(scopes) != 1):
            blocked("F51_OWNER_MAPPING_INVALID")
        scope_id = rows[0]["scope_id"]
        expected = sorted(scopes[scope_id]["material_front_refs"])
        if (owner.get("scope_id") != scope_id or
                owner.get("front_ids") != expected or
                set(by_front) != set(expected)):
            blocked("F51_OWNER_FRONT_COVERAGE_INVALID")
        for fid in expected:
            f = by_front[fid]
            if (f.get("scope_ids") != [scope_id] or
                    f.get("obligation_mode") not in ("REQUIRED", "REUSE_AS_IS", "NOT_APPLICABLE") or
                    f.get("closure") not in ("CLOSED", "BLOCKED")):
                blocked("F51_OWNER_FRONT_COVERAGE_INVALID")
            fronts.append({"front_id":fid, "front_kind":KIND["BACKEND"],
                           "status":f["obligation_mode"],"closure":f["closure"],
                           "scope_refs":[scope_id]})
            matrix.append({"scope_id":scope_id,"front_id":fid,
                           "front_status":f["obligation_mode"],
                           "front_closure":f["closure"],
                           "effect_on_scope":"PRESERVE" if f["closure"]=="CLOSED"
                           else "BLOCKS"})
    else:
        for a in rows:
            f = by_front[a["front_id"]]
            fronts.append({"front_id":a["front_id"],"front_kind":KIND[a["area"]],
                           "status":f["obligation_mode"],"closure":f["closure"],
                           "scope_refs":[a["scope_id"]]})
            matrix.append({"scope_id":a["scope_id"],"front_id":a["front_id"],
                           "front_status":f["obligation_mode"],"front_closure":f["closure"],
                           "effect_on_scope":"PRESERVE" if f["closure"]=="CLOSED" else "BLOCKS"})
    snapshot = {"schema_version":"PROGRAMMING_CONTEXT_SNAPSHOT_V1",
        "target_granularity":{"level":package["classification"]["target_granularity"],
                              "target_ref":package["request_context"]["target_ref"]},
        "scope_readiness":[{"scope_id":sid,
                            "status":"READY" if s["readiness_candidate"]=="READY_CANDIDATE" else "BLOCKED",
                            "material_front_refs":s["material_front_refs"]}
                           for sid,s in sorted(scopes.items())],
        "material_front_coverage":{"all_material_fronts_accounted":True,
              "unmapped_material_signals":[],"material_fronts":fronts},
        "scope_front_matrix":matrix}
    mapping = {"state":"SOURCE_ONLY_CANDIDATE","source_ref":"fixture://cp33/domain-mapping",
       "version":"CP33_LOCAL_V1",
       "front_kind_domains":{KIND[a]:[DOMAIN[a]] for a in sorted(AREAS)},
       "domain_stack_layers":{DOMAIN[a]:[a] for a in sorted(AREAS)}}
    pg01 = {"source":"PG01_C4","architecture_repo":"fixture://sandbox",
         "architecture_commit":fixture["target_binding"]["base_head_sha"],
         "manifest_digest_sha256":digest(fixture),
         "architecture_profile":{"active_layers":sorted({r["area"] for r in rows})},
         "context_binding":{"context_id":"fixture://"+request_sha[:16],
                            "context_sha256":request_sha,
                            "receipt_ref":"fixture://pg01/unattested"}}
    return snapshot,mapping,pg01


def _policy():
    contract = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    if contract.get("schema_version")!="PROGRAMMING_SOLUTION_PARTITION_CONTRACT_V1":
        blocked("PG04_CONTRACT_INVALIDO")
    return contract


def _state_evidence(package, fixture, row):
    """NEW atoms cite their bounded reuse assessment; EXISTING atoms cite the
    target's verified implementation (as-is) and the sealed reuse assessment
    that defines what this request changes (delta)."""
    if package["classification"]["implementation_state"]!="EXISTING":
        return {"bounded_reuse_assessment_ref":"fixture://a3/reuse/"+row["atom_id"]}
    target=package["request_context"]["target_ref"]
    scope=[f for f in package.get("non_atomized_fronts",[])
           if f.get("obligation_mode")=="MODIFY_SCOPE"]
    reuse=fixture.get("reuse_assessment_sha256")
    if not scope or not isinstance(reuse,str) or not re.fullmatch(r"[0-9a-f]{64}",reuse):
        blocked("LOTES_MODIFICACION_SIN_EVIDENCIA")
    return {"as_is_ref":"impl://"+target,
            "delta_ref":"reuse-assessment://sha256:"+reuse+"#"+row["atom_id"]}


def _source_chain(package, fixture, rows, sha, state):
    snapshot,mapping,pg01 = _source_inputs(package, rows, fixture, sha, state)
    pg02 = classify_with_outcome(snapshot,mapping,pg01_binding=pg01)
    if pg02.get("status")!="CANDIDATE_NOT_ADMITTED" or any(
            s["state"]!="READY_FOR_CLASSIFICATION" for s in pg02["candidate"]["scopes"]):
        blocked("PG02_NO_CLASIFICA:"+str(pg02.get("reason_code","NON_READY_SCOPE")))
    contract = _policy()
    requirements = package["requirements"]
    req_ids = sorted(x["requirement_id"] for x in requirements)
    acceptances = sorted("ACC-"+x for x in req_ids)
    stack = {"status":"CANDIDATE_NOT_ADMITTED","authority":False,
             "commit_sha":fixture["target_binding"]["base_head_sha"],
             "sources":[{"sha256":digest({"request_sha256":sha,"fixture":fixture})}]}
    strategy = prepare_strategy(
        classification=pg02,stack_evidence=stack,partition_contract=contract,
        requirement_ids=req_ids,acceptance_ids=acceptances,
        reuse_refs=["fixture://reuse-assessment"],capability_selector="FIXTURE_CANDIDATE_ONLY",
        alternatives=["REUSE_EXISTING","BUILD_NEW"],fallback="REQUIRES_DECISION")
    req_by_scope={}
    for r in requirements:
        req_by_scope.setdefault(r["scope_id"],[]).append(r)
    obligations=[]
    outcomes=[]
    for row in rows:
        rids=sorted(r["requirement_id"] for r in req_by_scope[row["scope_id"]])
        outcomes.append({"outcome_id":row["outcome_id"],
                         "business_outcome":row["business_outcome"],
                         "evidence_ref":"fixture://a7/"+row["front_id"]})
        obligations.append({
            "atom_id":row["atom_id"],"outcome_id":row["outcome_id"],
            "source_ref":"fixture://a7/"+row["front_id"],
            "scope_id":row["scope_id"],"risk_level":"MEDIUM",
            "semantic_rationale":"Explicit synthetic A7 material front, not an inferred code split",
            "write_scope_reason":"Paths declared in synthetic A9 planning evidence",
            "write_scope":sorted(row["paths"]),"shared_contract_refs":[],
            "implementation_state":package["classification"]["implementation_state"],
            **_state_evidence(package, fixture, row),
            "requirement_ids":rids,"acceptance_ids":["ACC-"+r for r in rids],
            "depends_on":sorted(row["depends_on"]),"coimplement_with":[]})
    from pg04_semantic_partition_candidate_v1 import PartitionBlocked
    try:
        partition=partition_by_semantic_outcome(strategy=strategy,partition_contract=contract,
                    obligations=obligations,outcome_registry=outcomes)
    except PartitionBlocked as exc:
        if str(exc)=="SOLUTION_DEPENDENCY_CYCLE":
            blocked("LOTES_CICLO")
        raise
    dossier=build_coverage_dossier(partition=partition,strategy=strategy,original_obligations=obligations)
    # DoD checks are unexecuted synthetic candidate obligations, never PASS.
    standard="STD-CP33-FIXTURE"
    standards=[{"standard_code":standard,"source_ref":"fixture://cp33/standards",
                "source_sha256":digest(contract),
                "applies_to_write_scopes":sorted({p for o in obligations for p in o["write_scope"]})}]
    registry=[{"validation_code":"CP33_VISIBLE_FIXTURE_CHECK","status":"ACTIVE",
               "source_ref":"fixture://cp33/offline-gate"}]
    plans=[]
    for sol in partition["solutions"]:
        checks=[{"check_id":"STD-"+sol["id"],"kind":"STANDARD",
                 "validation_code":"CP33_VISIBLE_FIXTURE_CHECK",
                 "input_ref":"fixture://standard/"+standard,
                 "requirement_ids":[],"acceptance_ids":[],"standard_code":standard}]
        checks += [{"check_id":"REQ-"+r,"kind":"REQUIREMENT",
                    "validation_code":"CP33_VISIBLE_FIXTURE_CHECK",
                    "input_ref":"fixture://requirement/"+r,"requirement_ids":[r],
                    "acceptance_ids":[]}
                   for r in sol["requirement_ids"]]
        checks += [{"check_id":"CHECK-"+a,"kind":"ACCEPTANCE",
                    "validation_code":"CP33_VISIBLE_FIXTURE_CHECK",
                    "input_ref":"fixture://acceptance/"+a,"requirement_ids":[],
                    "acceptance_ids":[a]}
                   for a in sol["acceptance_ids"]]
        checks += [{"check_id":"DEP-"+d,"kind":"DEPENDENCY",
                    "validation_code":"CP33_VISIBLE_FIXTURE_CHECK",
                    "input_ref":"fixture://dependency/"+d,
                    "requirement_ids":[],"acceptance_ids":[],"dependency_ids":[d]}
                   for d in sol["depends_on"]]
        plans.append({"solution_id":sol["id"],"standard_codes":[standard],"checks":checks})
    dod=prepare_dod(partition=partition,standards_catalog_version="CP33-FIXTURE-NOT-VERIFIED",
                    standards=standards,validation_registry=registry,solution_plans=plans)
    manifest={key:{"ref":"fixture://cp33/"+key,"sha256":value} for key,value in {
        "a9_package":digest(package),"pg03_strategy":strategy["candidate_sha256"],
        "pg04_partition_contract":digest(contract),
        "outcome_registry":digest(outcomes),"typed_obligations":digest(obligations)}.items()}
    manifest["source_head_sha"]=fixture["target_binding"]["base_head_sha"]
    review=prepare_partition_review_request(partition=partition,sources=manifest,
          producer_execution_id="fixture://cp33/pg04",coverage_dossier=dossier)
    pg04=assemble_pg04_exit_candidate(partition=partition,dod=dod,
          coverage_dossier=dossier,review_request=review,
          target_binding=fixture["target_binding"])
    c1=prepare_pg05_c1(pg04_exit=pg04,work_code=WORK,slug="synthetic-lots")
    resolutions=[]
    for sol in pg04["solutions"]:
        resolutions.append({
          "solution_id":sol["solution_id"],
          "resolved_scopes":[{"scope_token":p,
            "derivation_ref":"fixture://cp33/l3/"+sol["solution_id"],
            "resources":[{"kind":"REPO_PATH","identity":p,
                          "source_ref":"fixture://cp33/path/"+sol["solution_id"]}]}
              for p in sol["write_scope_candidates"]],
          "shared_read_refs":[],"l3_structure_ref":"fixture://cp33/l3"})
    c2=prepare_pg05_c2(pg04_exit=pg04,pg05_c1=c1,scope_resolutions=resolutions)
    if c2["collisions_for_pg05_c3"]:
        blocked("LOTE_COLISION_ESCRITURA")
    c3=prepare_pg05_c3(pg04_exit=pg04,pg05_c2=c2)
    proposals=[]
    for sol in c2["solution_scopes"]:
        proposals.append({"solution_id":sol["solution_id"],
             "source_head_sha":fixture["target_binding"]["base_head_sha"],
             "proposal_ref":"fixture://cp33/no-actual-code",
             "changes":[{"operation":"MODIFY","resource":copy.deepcopy(r),
                         "change_ref":"fixture://cp33/proposed-change/"+sol["solution_id"]}
                        for r in sol["write_resource_keys"]]})
    c4=prepare_pg05_c4(pg04_exit=pg04,pg05_c2=c2,pg05_c3=c3,change_proposals=proposals)
    parts={"pg04_exit":pg04,"pg05_c1":c1,"pg05_c2":c2,"pg05_c3":c3,"pg05_c4":c4}
    source_manifest={"source_head_sha":fixture["target_binding"]["base_head_sha"],
        **{name:{"ref":"fixture://cp33/"+name,"sha256":output["candidate_sha256"]}
           for name,output in parts.items()}}
    c5=prepare_pg05_assurance_request(pg04_exit=pg04,pg05_c1=c1,pg05_c2=c2,
        pg05_c3=c3,pg05_c4=c4,source_manifest=source_manifest,
        producer_execution_id="fixture://cp33/pg05")
    handoff=assemble_pg05_pg06_candidate(pg04_exit=pg04,pg05_c1=c1,
        pg05_c2=c2,pg05_c3=c3,pg05_c4=c4,pg05_c5=c5)
    outputs={"PG02":pg02["candidate"],"PG03":strategy,"PG04":partition,
        "PG04_C7":dossier,"PG04_DOD":dod,"PG04_REVIEW":review,"PG04_EXIT":pg04,
        "PG05_C1":c1,"PG05_C2":c2,"PG05_C3":c3,"PG05_C4":c4,
        "PG05_C5":c5,"PG05_EXIT":handoff}
    return outputs


def _selector(dsn, project, area, paths):
    def prepare(request, project_ref, selected_area, files):
        return call(dsn,"public.lf_profile_selector_semantic_prepare_v3_exp("+
                    ",".join((lit(request),lit(project_ref),lit(selected_area),sql_json(files)))+")")
    def finalize(request, draft):
        return call(dsn,"public.lf_profile_selector_semantic_finalize_v2_exp("+
                    sql_json(request)+","+sql_json(draft)+")")
    return prepare,finalize


def _rules(dsn, project):
    q="COALESCE((SELECT jsonb_agg(jsonb_build_object('area',area,'path_prefix',path_prefix) ORDER BY area,path_prefix) FROM public.lf_project_area_pattern_exp WHERE project_ref="+lit(project)+"),'[]'::jsonb)"
    rules=call(dsn,q)
    if not isinstance(rules,list) or not rules:
        blocked("SELECTOR_REQUIERE_ENTORNO")
    return rules


def _produce_lots(package, fixture, rows, outputs, dsn):
    pg04=outputs["PG04_EXIT"]
    c2=outputs["PG05_C2"]
    rules=_rules(dsn,fixture["project_ref"])
    sols=pg04["solutions"]
    by_atom={r["atom_id"]:r for r in rows}
    declarations=[]
    for sol in sols:
        areas={by_atom[a]["area"] for a in sol["atom_ids"]}
        if len(areas)!=1:
            blocked("LOTE_MULTIAREA")
        declarations.append({"solution_id":sol["solution_id"],
            "area":next(iter(areas)),
            "paths":[r["identity"] for r in next(x for x in c2["solution_scopes"]
                if x["solution_id"]==sol["solution_id"])["write_resource_keys"]]})
    try:
        area_overlay=declare_pg04_areas(pg04_exit=pg04,project_ref=fixture["project_ref"],
                                        lot_declarations=declarations,project_rules=rules)
    except ValueError as exc:
        if str(exc) in ("LOTE_MULTI_AREA","LOTE_ROUTE_CONFLICT","LOTE_AREA_MISMATCH"):
            blocked("LOTE_MULTIAREA")
        raise
    lots=[]
    assignment_hashes={}
    currentness_hashes={}
    for dec in declarations:
        sid,area,paths=dec["solution_id"],dec["area"],dec["paths"]
        lot=pg04_area_lot(pg04_exit=pg04,pg05_c2=c2,pg04_areas=area_overlay,
                          solution_id=sid,area=area,paths=paths)
        prepare,finalize=_selector(dsn,fixture["project_ref"],area,paths)
        request_wrap=prepare(package["request_context"]["intent"],fixture["project_ref"],area,paths)
        if request_wrap.get("status")!="READY":
            blocked("SELECTOR_REQUIERE_ENTORNO")
        request=request_wrap["request"]
        if fixture["schema_version"]=="T1_ATOMIZED_INPUTS_V1":
            # Selector input comes from versioned, source-pinned project policy;
            # SQL PG05 validates candidate eligibility and finalizes selection.
            policy_path = ROOT / "pilot/orchestrator/atomize_rules_v1.json"
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            selector_policy = policy.get("profile_resolution", {})
            source = ROOT / selector_policy.get("source_ref", "")
            if (policy.get("schema_version") != "T1_ATOMIZE_RULES_V1"
                    or selector_policy.get("project_ref") != fixture["project_ref"]
                    or not source.is_file()):
                blocked("SELECTOR_T1_POLICY_INVALID")
            preference = selector_policy.get("area_to_profile", {}).get(area)
            if (not isinstance(preference, str) or
                    preference not in source.read_text(encoding="utf-8")):
                blocked("SELECTOR_T1_POLICY_INVALID")
            candidates = request["candidate_profiles"]
            if preference not in {x["profile_code"] for x in candidates}:
                blocked("SELECTOR_T1_PROFILE_NOT_CANDIDATE")
        else:
            preference=fixture["profile_choices"].get(area)
            if not preference:
                blocked("SELECTOR_REQUIERE_DECISION")
        matches=[p for p in request["candidate_profiles"] if p["profile_code"]==preference]
        if len(matches)!=1:
            blocked("SELECTOR_PERFIL_NO_CANDIDATO")
        evidence=matches[0]["descriptor"]["selection_evidence"][0]
        draft={"decision":"SELECTED","selected_profile_code":preference,
             "ambiguous_profile_codes":[],"reason":"Preferencia explícita de fixture sintético; validada por SQL",
             "evidence_refs":[{"profile_code":preference,"kind":evidence["kind"],
                               "source_section":evidence["source_section"]}],
             "material_ambiguities":[]}
        assignment=assign_pg05(lot=lot,project_ref=fixture["project_ref"],
            literal_request=package["request_context"]["intent"],
            model_draft=draft,prepare=prepare,finalize=finalize)
        if assignment.get("status")!="SELECTED":
            blocked("SELECTOR_REQUIERE_DECISION")
        current=pg06_currentness(assignment=assignment,lot=lot,
             prepare=prepare,finalize=finalize)
        original=next(s for s in sols if s["solution_id"]==sid)
        lots.append({"id":sid,"area":area,"profile_code":assignment["profile_code"],
            "write_paths":paths,"depends_on":original["depends_on"],
            "requirement_ids":original["requirement_ids"],
            "production_authority":False,"handoff_allowed":False,
            "pg04_exit_sha256":pg04["candidate_sha256"],
            "pg05_c2_sha256":c2["candidate_sha256"],
            "bridge_lot_sha256":lot["lot_sha256"],
            "profile_assignment_sha256":assignment["assignment_sha256"],
            "profile_currentness_sha256":current["currentness_sha256"]})
        assignment_hashes[sid]=assignment["assignment_sha256"]
        currentness_hashes[sid]=current["currentness_sha256"]
    # Pin the complete bytes of every actual producer output; a few producers
    # intentionally have no candidate_sha256 property (do not add one to LF).
    hashes={key:digest(value) for key,value in outputs.items()}
    hashes["PG04_AREA_OVERLAY"]=area_overlay["area_overlay_sha256"]
    return topo(lots),hashes,assignment_hashes,currentness_hashes


def modify_scope_paths(package):
    """repo://path@sha256 MODIFY_SCOPE fronts of an EXISTING package -> {path: sha}."""
    scope={}
    if package.get("classification",{}).get("implementation_state")!="EXISTING":
        return scope
    for front in package.get("non_atomized_fronts",[]):
        ref=front.get("candidate_ref") if isinstance(front,dict) else None
        if (front.get("obligation_mode")=="MODIFY_SCOPE" and isinstance(ref,str)
                and ref.startswith("repo://") and "@" in ref):
            path,_,sha=ref[len("repo://"):].rpartition("@")
            scope[path]=sha
    return scope


def _existing_suite_ref(root, rel, files, retained):
    """CHG-0709 (M1): a suite already integrated in the base at the exact path
    this characterization would create. None = absent (plan a new lot); a ref
    when it covers exactly the pinned requirements; a typed block otherwise.
    Never a second suite for the same pins."""
    import baseline_artifact
    state,data=baseline_artifact.versioned(root,rel)
    if state==baseline_artifact.ABSENT:
        return None
    if state!=baseline_artifact.OK:
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:NO_VERSIONADA")
    # Structural shape first (R2): characterization_covers assumes a list of
    # strings in "covers" and a list in "cases"; any other shape must block
    # typed here, never surface as TypeError from set()/sorted().
    try:
        suite=json.loads(data.decode("utf-8"))
    except (UnicodeError,ValueError):
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_ARCHIVO_INVALIDO")
    # CHG-1079: the suite's optional precondition (validated by covers.check).
    if (not isinstance(suite,dict) or not {"covers","cases"}<=set(suite)
            or not set(suite)<={"covers","cases","precondition"}
            or not isinstance(suite["cases"],list)
            or not all(isinstance(case,dict) for case in suite["cases"])):
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_ARCHIVO_INVALIDO")
    if (not isinstance(suite["covers"],list)
            or not all(isinstance(r,str) for r in suite["covers"])):
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_COVERS_INVALIDO")
    from pilot.worker_v08 import characterization_covers as covers
    try:
        count=covers.check(Path(root),rel,retained)
    except covers.CoverageBlocked as exc:
        code,_,detail=str(exc).partition(":")
        if code=="CARACTERIZACION_COBERTURA_INCOMPLETA" and detail:
            blocked("CARACTERIZACION_SUITE_EXISTENTE_NO_CUBRE:"+detail)
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:"+
                (code if re.fullmatch(r"[A-Z0-9_]{1,80}",code) else "INVALIDA"))
    except (TypeError,ValueError,KeyError,AttributeError):
        # Defensive: a case shape the browser-case checker cannot read.
        blocked("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_ARCHIVO_INVALIDO")
    return {"suite_path":rel,"suite_sha256":baseline_artifact.sha256(data),
            "characterized_files":files,"characterized_requirement_ids":retained,
            "coverage":"CARACTERIZACION_COBERTURA_OK:"+str(count)}


def _characterization_lots(package, folder, lots, root=ROOT):
    """Before a FRONTEND lot rewrites the target's own existing files, a
    characterization lot pins the behavior reused there as visible browser
    cases. It implements no requirement and writes only a new suite file.
    Java sources keep their existing-test protection and need none.

    CHG-0709 (M1): the suite path is deterministic (same lot, files and pins
    give the same id), so re-requesting a screen may find it already
    integrated in the base. Then no lot is planned and the dependent lot
    carries a characterization_ref to that protected suite."""
    scope=modify_scope_paths(package)
    report=folder/"reuse_assessment.json"
    if not report.is_file():
        return lots
    rows=json.loads(report.read_text("utf-8")).get("obligations",[])
    out=copy.deepcopy(lots)
    added=[]
    reused=False
    for lot in out:
        if not scope:
            break
        if lot.get("area")!="FRONTEND" or lot.get("lot_kind"):
            continue
        # Every non-Java file this lot rewrites that carries reused behavior
        # (the target's own files or a declared extension point elsewhere).
        writes={p for p in lot.get("write_paths",[]) if not p.endswith(".java")}
        pinned={(ref.get("path"),row["requirement_id"]) for row in rows
                if row.get("decision")=="REUSE_AS_IS"
                for ref in row.get("reuse_context",[])
                if isinstance(ref,dict) and ref.get("path") in writes}
        files=sorted({p for p,_ in pinned})
        retained=sorted({r for _,r in pinned})
        if not files or not retained:
            continue
        char_id="SOL-K"+hashlib.sha256(("|".join([lot["id"]]+files+retained)).encode()).hexdigest()[:12]
        if any(x["id"]==char_id for x in out+added):
            blocked("CARACTERIZACION_ID_DUPLICADO")
        from pilot.config import project_config as _pc
        suites=[r.rstrip("/") for r in _pc.area_component("FRONTEND","npm")["test_roots"]
                if r.rstrip("/").endswith("visible-tests")]
        if len(suites)!=1:
            blocked("CARACTERIZACION_SIN_SUITE_VISIBLE")
        existing=_existing_suite_ref(root,suites[0]+"/"+char_id.lower()+".json",files,retained)
        if existing is not None:
            lot["characterization_ref"]=existing
            reused=True
            continue
        added.append({"id":char_id,"area":"FRONTEND","lot_kind":"CHARACTERIZATION",
                      "profile_code":lot["profile_code"],
                      "write_paths":[suites[0]+"/"+char_id.lower()+".json"],"depends_on":[],"requirement_ids":[],
                      "characterized_requirement_ids":retained,
                      "characterized_files":files,
                      "characterizes_lot":lot["id"],
                      "production_authority":False,"handoff_allowed":False,
                      "producer_route":"T7_CHARACTERIZATION_NOT_PG04_PG05"})
        lot["depends_on"]=sorted(set(lot["depends_on"]+[char_id]))
        lot["characterized_by"]=char_id
    # CHG-0960: the BACKEND twin, planned only where the template generator
    # would otherwise stop with REUTILIZACION_INDETERMINADA.
    _backend_characterization_lots(folder,rows,out,added,root)
    if added:
        return topo(out+added)
    return out if reused else lots


def _reexamined_lots(folder, lots):
    """CHG-1112 (owner decision 21/12/2026, F-LOTS-LAYOUT-RULES-NOT-REEXAMINED):
    a lot that rewrites a file holding a rule reused as is examines that rule
    again (reuse_assessment.rewritten_reuse). Only a receipt that records the
    policy (a new request) adds the field; any other plan is returned as is,
    byte for byte. Reads the complete analysis.json for the areas, as the
    BACKEND characterization does (the planning package omits reused rows)."""
    from pilot.orchestrator import reuse_assessment as ra
    report=Path(folder)/"reuse_assessment.json"
    if report.is_symlink() or not report.is_file():
        return lots
    receipt=json.loads(report.read_text("utf-8"))
    if receipt.get(ra.REEXAMINE_KEY) is None:
        return lots
    analysis=Path(folder)/"analysis.json"
    if analysis.is_symlink() or not analysis.is_file():
        blocked("REEXAMEN_SIN_ANALISIS")
    found=ra.rewritten_reuse(receipt,lots,json.loads(analysis.read_text("utf-8")))
    if not found:
        return lots
    out=copy.deepcopy(lots)
    for lot in out:
        rows=found.get(lot.get("id"))
        if rows:
            lot["reexamined_requirement_ids"]=[row["requirement_id"] for row in rows]
    return out


def _backend_unprotected(package, rows, modify_scope, lot, root):
    """CHG-0960: the (source, requirement, endpoints) triples of a BACKEND lot
    whose reused behavior no visible test protects. Mirrors exactly the check
    generate_chain.generate applies to the same lot, so a plan gets a BACKEND
    characterization lot if and only if its template would otherwise stop
    with REUTILIZACION_INDETERMINADA for want of an existing test. Pairs that
    the generator rejects for another reason (not REUSE_AS_IS, no matching
    EXTEND, no MODIFY_SCOPE pin, a missing source or no reused endpoint) are
    left out: they keep stopping exactly as before."""
    import generate_chain
    scope_by_requirement={r["requirement_id"]:r["scope_id"]
                          for r in package.get("requirements",[])
                          if isinstance(r,dict) and "requirement_id" in r and "scope_id" in r}
    paths=set(lot.get("write_paths",[]))
    active={scope_by_requirement[r] for r in lot.get("requirement_ids",[])
            if r in scope_by_requirement}
    selected=[r for r in rows if isinstance(r,dict)
              and scope_by_requirement.get(r.get("requirement_id")) in active]
    extended={(r.get("path"),r.get("sha256")) for r in selected
              if r.get("decision")=="EXTEND"
              and r.get("requirement_id") in lot.get("requirement_ids",[])
              and isinstance(r.get("write_paths"),list)
              and r.get("path") in r["write_paths"]}
    result=[]
    for row in selected:
        if row.get("decision")!="REUSE_AS_IS":
            continue
        endpoints=row.get("reused_endpoints",[])
        if (not isinstance(endpoints,list) or not endpoints
                or not all(isinstance(e,str) and " " in e for e in endpoints)):
            continue
        for ref in row.get("reuse_context",[]):
            if not isinstance(ref,dict):
                continue
            src,sha=ref.get("path"),ref.get("sha256")
            if (not isinstance(src,str) or src not in paths or not src.endswith(".java")
                    or not (Path(root)/src).is_file()
                    or not ((src,sha) in extended or modify_scope.get(src)==sha)):
                continue
            try:
                generate_chain._existing_behavior_tests(root,src,endpoints)
            except ValueError:
                result.append((src,row["requirement_id"],tuple(endpoints)))
    return result


def _backend_characterization_lots(folder, rows, out, added, root):
    """CHG-0960: before a BACKEND lot rewrites existing Java sources whose
    reused behavior no visible test protects, plan one characterization lot
    that writes a single new JUnit test of the CURRENT behavior (no code
    change). A backend that already has its tests gets nothing; the FRONTEND
    characterization above is unchanged.

    Reads the complete analysis.json, as generate_chain.generate does: the
    package T7 plans with omits fully reused scopes, whose requirements are
    exactly the reused behavior to protect."""
    import backend_characterization as bc
    analysis=Path(folder)/"analysis.json"
    if (not any(l.get("area")=="BACKEND" and not l.get("lot_kind") for l in out)
            or analysis.is_symlink() or not analysis.is_file()):
        return
    package=json.loads(analysis.read_text("utf-8"))
    modify_scope=modify_scope_paths(package)
    for lot in list(out):
        if lot.get("area")!="BACKEND" or lot.get("lot_kind"):
            continue
        pinned=_backend_unprotected(package,rows,modify_scope,lot,root)
        if not pinned:
            continue
        files=sorted({src for src,_,_ in pinned})
        retained=sorted({req for _,req,_ in pinned})
        endpoints=sorted({e for _,_,eps in pinned for e in eps})
        char_id="SOL-K"+hashlib.sha256(("|".join([lot["id"]]+files+retained)).encode()).hexdigest()[:12]
        if any(x["id"]==char_id for x in out+added):
            blocked("CARACTERIZACION_ID_DUPLICADO")
        try:
            path=bc.test_path(char_id,files)
        except bc.CharacterizationPathError as exc:
            blocked(str(exc))
        if (Path(root)/path).exists():
            # Deterministic path already integrated, yet no test names a
            # reused route: never a second suite, never a guess.
            blocked("CARACTERIZACION_SUITE_EXISTENTE_NO_CUBRE:"+",".join(retained))
        # It runs after the lots the extending lot already waits for (a DATA
        # lot of the same plan may change the stored behavior): it pins what
        # the extending lot will find when it starts, nothing older.
        added.append({"id":char_id,"area":"BACKEND","lot_kind":"CHARACTERIZATION",
                      "profile_code":lot["profile_code"],
                      "write_paths":[path],"depends_on":sorted(lot["depends_on"]),"requirement_ids":[],
                      "characterized_requirement_ids":retained,
                      "characterized_files":files,
                      "characterized_endpoints":endpoints,
                      "characterizes_lot":lot["id"],
                      "production_authority":False,"handoff_allowed":False,
                      "producer_route":"T7_CHARACTERIZATION_NOT_PG04_PG05"})
        lot["depends_on"]=sorted(set(lot["depends_on"]+[char_id]))
        lot["characterized_by"]=char_id


# CHG-0709 (M2): contract_validate codes meaning the existing contract cannot
# be reused nor extended as is: it cannot be read or parsed, or (owner
# decision, R6) it carries an unredacted secret example. Any other semantic
# validation failure means the contract exists but does not yet satisfy the
# skeleton: a CONTRATO lot extends it. Skeleton/context errors (R3) are
# checked before and block with their own code.
CONTRACT_UNREADABLE = {"CONTRACT_FILE_INVALID", "CONTRACT_YAML_INVALID",
                       "CONTRACT_OPENAPI_INVALID", "CONTRACT_SPEC_VALIDATOR_UNAVAILABLE",
                       "CONTRACT_SECRET_EXAMPLE"}


# CHG-1228: only a request created after this moment (its request_meta.json
# date); every earlier plan is computed as it was.
CONTRACT_AREA_SPLIT_AFTER = "2026-12-29T00:00:00Z"


def _attested_contract_requirements(root, path):
    """CHG-1228: the requirements the registry of implemented lots attests for
    these exact contract bytes: an ATTESTED entry of a CONTRATO lot (CP3.5: its
    hidden exam passed and the Train integrated it) whose file is this one with
    this sha256. A contract changed since, or never examined, gives nothing."""
    registry=Path(root)/"pilot/registry/implemented.json"
    if registry.is_symlink() or not registry.is_file():
        return set()
    sha=hashlib.sha256((Path(root)/path).read_bytes()).hexdigest()
    out=set()
    try:
        for row in json.loads(registry.read_text("utf-8"))["entries"]:
            if (row.get("area")=="CONTRATO" and row.get("status")=="ATTESTED"
                    and [(f["path"],f["sha256"]) for f in row["files"]]==[(path,sha)]):
                out.update(row["requirement_ids"])
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return set()
    return out


def _declared_by_its_rule(root, run, path, spec, skeleton):
    """CHG-1228: (skeleton, {split id: origin id}) with each area split the contract does not name
    (REQ-<rule>-FRONTEND) replaced by the requirement A9 derived it from
    (derived_from_requirement_id, same text) when the contract names that one;
    None when there is nothing to replace.

    A9 splits a rule by area according to where its open finding or its reuse
    lies, so the split can be new although the rule, its operations, fields
    and errors are already in the integrated contract. Only the id is
    replaced: the caller validates everything else again. A requirement that
    is not such a split, whose origin the contract does not name or no passed
    exam of these same contract bytes attests, or whose rule declares its own
    operations stays as it is (an extension lot)."""
    from pilot.ux.visual_lot import request_date
    created=request_date(root,run)
    if not created or created<=CONTRACT_AREA_SPLIT_AFTER:
        return None
    import contract_validate
    package=json.loads((storage_path("requests_root",root=Path(root))/run/"analysis.json").read_text("utf-8"))
    by_id={r["requirement_id"]:r for r in package.get("requirements",[])}
    declaring={r.get("requirement_id") for r in package.get("applicable_rules",[])
               if isinstance(r.get("valor_config"),dict)
               and "required_contract_operations" in r["valor_config"]}
    named={rid for _,_,op in contract_validate.operations(spec) for rid in op["x-requirement-ids"]}
    attested=_attested_contract_requirements(root,path)
    known={}
    for rid in skeleton["requirement_ids"]:
        row=by_id.get(rid,{})
        origin=row.get("derived_from_requirement_id")
        if (rid not in named and origin in named and origin in attested and origin in by_id
                and row.get("execution_area") in ("BACKEND","FRONTEND")
                and rid==origin+"-"+row["execution_area"]
                and row.get("outcome")==by_id[origin].get("outcome")
                and not {rid,origin}&declaring):
            known[rid]=origin
    if not known:
        return None
    out=copy.deepcopy(skeleton)
    out["requirement_ids"]=sorted({known.get(rid,rid) for rid in skeleton["requirement_ids"]})
    return out,known


def _readable_contract(root, path):
    """The parsed contract versioned at ``path``; a typed block when it cannot
    be read or carries an unredacted secret example. Any other example defect
    is a semantic gap for the caller."""
    import contract_validate
    try:
        spec=contract_validate.load(Path(root)/path)
    except contract_validate.ContractBlocked as exc:
        code=str(exc).split(":",1)[0]
        blocked("T2_CONTRACT_EXISTENTE_INVALIDO:"+
                (code if code in CONTRACT_UNREADABLE else "CONTRACT_OPENAPI_INVALID"))
    try:
        contract_validate._examples(spec)
    except contract_validate.ContractBlocked as exc:
        if str(exc).split(":",1)[0]=="CONTRACT_SECRET_EXAMPLE":
            blocked("T2_CONTRACT_EXISTENTE_INVALIDO:CONTRACT_SECRET_EXAMPLE")
    return spec


def _existing_contract_reuse(root, run, path, module, requirement_ids):
    """CHG-0709 (M2): None = plan the CONTRATO lot as today (absent contract,
    or present but not satisfying the skeleton); a contract_reuse record when
    the contract versioned in the base already passes the lot's own acceptance
    validation (contract_validate.validate) against the skeleton T7 generates
    for this run; a typed block when it cannot be read."""
    import baseline_artifact
    state,data=baseline_artifact.versioned(root,path)
    if state==baseline_artifact.ABSENT:
        return None
    if state!=baseline_artifact.OK:
        blocked("T2_CONTRACT_EXISTENTE_INVALIDO:NO_VERSIONADA")
    import generate_chain
    import contract_validate
    try:
        skeleton=generate_chain.contract_skeleton(root,run,module,requirement_ids)
        # CHG-0975: the reuse decision stays M2's (the skeleton's coverage); a
        # reused contract that differs from the ficha stops T7 with its own
        # PG-10 decision (contract_ficha), it is not silently re-planned.
        skeleton.pop("ficha_api",None)
    except (contract_validate.ContractBlocked,ValueError,KeyError,TypeError,OSError) as exc:
        code=str(exc).split(":",1)[0]
        blocked(code if re.fullmatch(r"[A-Z0-9_]{1,80}",code) else "T2_SKELETON_INPUT_INVALID")
    try:
        # R3: an invalid skeleton or reuse context is a planning error, never
        # evidence that the contract needs extending.
        contract_validate._check_skeleton(skeleton,module)
    except contract_validate.ContractBlocked as exc:
        code=str(exc).split(":",1)[0]
        blocked(code if re.fullmatch(r"[A-Z0-9_]{1,80}",code) else "T2_SKELETON_INPUT_INVALID")
    # R6.1: the sensitive-example check runs on the parsed contract BEFORE
    # validate() classifies semantic gaps, so a secret blocks even when the
    # contract also has another defect that validate() reports first. It is
    # contract_validate's own loader and detector, not a second detector.
    # Any other example defect stays a semantic gap, classified below.
    spec=_readable_contract(root,path)
    try:
        contract_validate.validate(Path(root)/path,skeleton,module)
    except contract_validate.ContractBlocked as exc:
        code=str(exc).split(":",1)[0]
        if code in CONTRACT_UNREADABLE:
            blocked("T2_CONTRACT_EXISTENTE_INVALIDO:"+code)
        # CHG-1228: a missing id may be only the area split of a rule the
        # contract already names; everything else is validated again.
        same=(_declared_by_its_rule(root,run,path,spec,skeleton)
              if code=="CONTRACT_REQ_COVERAGE_MISSING" else None)
        if same is None:
            return None
        try:
            contract_validate.validate(Path(root)/path,same[0],module)
        except contract_validate.ContractBlocked:
            return None
        for rid,origin in sorted(same[1].items()):
            print("T7_CONTRACT_REUSE:REGLA_YA_DECLARADA:"+rid+":"+origin,file=sys.stderr)
    return {"path":path,"sha256":baseline_artifact.sha256(data),
            "validated_with":"contract_validate"}


def _t2_contract_lots(fixture, lots, root=ROOT, run=None):
    """Add source-owned contract stage *outside* pinned PG04/PG05 outputs.

    These rows must never be passed to PG02–PG05: those producers do not
    support CONTRATO as an execution area, and their receipts are immutable.

    CHG-0709 (M2): with a T7 run (run given), a contract already integrated in
    the base that satisfies this run's skeleton is reused: no CONTRATO lot is
    planned and the linked BACKEND/FRONTEND lots keep contract_context_ref to
    it, plus contract_module and contract_reuse (path, sha256, validator).
    """
    items = [x for x in fixture.get("atoms", [])
             if x.get("area") == "CONTRATO"]
    if not items:
        return lots
    policy_path = ROOT / "pilot/orchestrator/atomize_rules_v1.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    t2 = policy.get("contract_lot", {})
    if (t2.get("schema_version") != "T2_CONTRACT_LOT_POLICY_V1"
            or policy.get("profile_resolution", {}).get("area_to_profile", {}).get("CONTRATO")
            != policy.get("profile_resolution", {}).get("area_to_profile", {}).get("BACKEND")):
        blocked("T2_CONTRACT_POLICY_INVALID")
    by_id = {x["atom_id"]: x for x in fixture["atoms"]}
    if len(by_id) != len(fixture["atoms"]):
        blocked("T2_CONTRACT_ATOM_DUPLICATE")
    out = copy.deepcopy(lots)
    for item in items:
        if (item.get("depends_on") != []
                or len(item.get("paths", [])) != 1
                or item["paths"][0] != t2["write_path"].format(module=item["functional_module"])
                or not item.get("source_refs") or not item.get("requirement_ids")):
            blocked("T2_CONTRACT_SOURCE_INVALID")
        members = [a for a in fixture["atoms"]
                   if a.get("functional_module") == item["functional_module"]
                   and a.get("area") in ("BACKEND", "FRONTEND")]
        if {m["area"] for m in members} != {"BACKEND", "FRONTEND"}:
            blocked("T2_CONTRACT_UNPAIRED")
        linked = []
        for row in out:
            if row["area"] not in ("BACKEND", "FRONTEND"):
                continue
            if any(set(atom["paths"]) == set(row["write_paths"]) for atom in members):
                linked.append(row)
        if {x["area"] for x in linked} != {"BACKEND", "FRONTEND"}:
            blocked("T2_CONTRACT_LOTS_UNBOUND")
        contract_id = "SOL-C" + item["atom_id"].split("-")[-1]
        if any(x["id"] == contract_id for x in out):
            blocked("T2_CONTRACT_ID_DUPLICATE")
        reuse = (_existing_contract_reuse(root, run, item["paths"][0],
                                          item["functional_module"], item["requirement_ids"])
                 if run is not None else None)
        if reuse is not None:
            for member in linked:
                member["contract_context_ref"] = item["paths"][0]
                member["contract_module"] = item["functional_module"]
                member["contract_reuse"] = reuse
            continue
        row = {"id": contract_id, "area": "CONTRATO",
               "profile_code": policy["profile_resolution"]["area_to_profile"]["CONTRATO"],
               "write_paths": item["paths"], "depends_on": [],
               "requirement_ids": item["requirement_ids"],
               "production_authority": False, "handoff_allowed": False,
               "contract_module": item["functional_module"],
               "contract_source_refs": item["source_refs"],
               "producer_route": "T2_ORCHESTRATOR_NOT_PG04_PG05",
               "profile_resolution_ref": "pilot/orchestrator/atomize_rules_v1.json"}
        out.append(row)
        for member in linked:
            member["depends_on"] = sorted(set(member["depends_on"] + [contract_id]))
            member["contract_context_ref"] = item["paths"][0]
    return topo(out)


def _t3_infra_lots(package, fixture, lots):
    """Project the allowlist-vetted INFRA atom around untouched PG02–PG05."""
    atoms = [a for a in fixture.get("atoms", []) if a.get("area") == "INFRA"]
    if not atoms:
        return lots
    if len(atoms) != 1:
        blocked("T3_INFRA_ATOM_DUPLICATE")
    atom = atoms[0]
    from pilot.orchestrator import infra_lot
    allowlist = infra_lot.policy()
    rules = json.loads((ROOT/"pilot/orchestrator/atomize_rules_v1.json").read_text())
    if (rules.get("infra_lot", {}).get("schema_version") != "T3_INFRA_POLICY_V1"
            or rules["infra_lot"]["profile_area"] != "BACKEND"
            or rules["profile_resolution"]["area_to_profile"].get("INFRA") !=
                rules["profile_resolution"]["area_to_profile"]["BACKEND"]):
        blocked("T3_INFRA_POLICY_INVALID")
    missing, _ = infra_lot.unresolved(
        package,
        [a for a in fixture["atoms"] if a.get("area") in ("DATA","BACKEND","FRONTEND")])
    if missing != atom["missing_dependencies"]:
        blocked("T3_DEPENDENCY_DRIFT")
    paths = atom.get("paths", [])
    allowed = infra_lot.allowed_paths(allowlist)
    if (not paths or len(paths) > allowlist["infra"]["max_changed_files"]
            or len(paths) != len(set(paths)) or set(paths) - allowed):
        blocked("T3_INFRA_SCOPE_INVALID")
    out = copy.deepcopy(lots)
    lot_id = "SOL-I" + atom["atom_id"].split("-")[-1]
    if any(row["id"] == lot_id for row in out):
        blocked("T3_INFRA_ID_DUPLICATE")
    row = {
        "id": lot_id, "area": "INFRA",
        "profile_code": rules["profile_resolution"]["area_to_profile"]["INFRA"],
        "write_paths": sorted(paths), "depends_on": [],
        "requirement_ids": atom["requirement_ids"],
        "infra_missing_dependencies": atom["missing_dependencies"],
        "infra_policy_ref": atom["policy_ref"],
        "production_authority": False, "handoff_allowed": False,
        "producer_route": "T3_ORCHESTRATOR_NOT_PG04_PG05",
        "profile_resolution_ref": "pilot/orchestrator/atomize_rules_v1.json"
    }
    out.append(row)
    linked = 0
    for member in out:
        if member["area"] == "INFRA":
            continue
        source = [a for a in fixture["atoms"]
                  if a.get("area") == member["area"] and
                  set(a.get("paths", [])) == set(member["write_paths"])]
        if source and atom["atom_id"] in source[0].get("depends_on", []):
            member["depends_on"] = sorted(set(member["depends_on"] + [lot_id]))
            member["infra_context_ref"] = atom["policy_ref"]
            linked += 1
    if not linked:
        blocked("T3_INFRA_CONSUMERS_UNBOUND")
    return topo(out)


def _active_after_reuse(package, fixture, folder):
    """Exclude only fully REUSE_AS_IS A9 scopes, with exact T7 receipt proof.

    The original package stays intact for intake hashes and audit. A generated
    atom cannot claim a skipped scope, and a partial scope never disappears.
    """
    omitted = fixture.get("reused_scopes")
    if omitted is None:
        return package
    receipt = folder / "reuse_assessment.json"
    if (not isinstance(omitted, list)
            or not isinstance(fixture.get("reuse_assessment_sha256"), str)
            or receipt.is_symlink() or not receipt.is_file()):
        blocked("LOTES_COBERTURA_INCOMPLETA")
    try:
        ledger = json.loads(receipt.read_text("utf-8"))
    except (OSError, ValueError):
        blocked("LOTES_COBERTURA_INCOMPLETA")
    if (ledger.get("schema_version") != "T7_REUSE_ASSESSMENT_V1"
            or hashlib.sha256(canonical(ledger)).hexdigest()
               != fixture["reuse_assessment_sha256"]):
        blocked("LOTES_COBERTURA_INCOMPLETA")
    reqs = {x["requirement_id"]: x for x in package["requirements"]}
    decisions = {x["requirement_id"]: x.get("decision") for x in ledger.get("obligations", [])}
    if set(decisions) != set(reqs) or len(ledger["obligations"]) != len(reqs):
        blocked("LOTES_COBERTURA_INCOMPLETA")
    by_scope = {}
    for row in package["requirements"]:
        by_scope.setdefault(row["scope_id"], set()).add(row["requirement_id"])
    skipped = set()
    for entry in omitted:
        if not isinstance(entry, dict) or set(entry) != {"scope_id", "requirement_ids"}:
            blocked("LOTES_COBERTURA_INCOMPLETA")
        sid, ids = entry["scope_id"], entry["requirement_ids"]
        if (sid in skipped or sid not in by_scope
                or not isinstance(ids, list)
                or set(ids) != by_scope[sid] or len(ids) != len(set(ids))
                or any(decisions[rid] != "REUSE_AS_IS" for rid in ids)):
            blocked("LOTES_COBERTURA_INCOMPLETA")
        skipped.add(sid)
    actual_skipped = {sid for sid, ids in by_scope.items()
                      if all(decisions[rid] == "REUSE_AS_IS" for rid in ids)}
    if skipped != actual_skipped:
        blocked("LOTES_COBERTURA_INCOMPLETA")
    if any(atom.get("scope_id") in skipped for atom in fixture.get("atoms", [])):
        blocked("LOTES_COBERTURA_INCOMPLETA")
    reused = {rid for rid, decision in decisions.items()
              if decision == "REUSE_AS_IS"}
    if not reused:
        return package
    active = copy.deepcopy(package)
    active["requirements"] = [x for x in active["requirements"]
                              if x["requirement_id"] not in reused]
    active["scope_proposals"] = [x for x in active["scope_proposals"]
                                 if x["scope_id"] not in skipped]
    active["applicable_rules"] = [
        x for x in active.get("applicable_rules", [])
        if x.get("requirement_id") not in reused]
    remaining = {x["requirement_id"] for x in active["requirements"]}
    fronts = []
    for front in active["material_fronts"]:
        if set(front.get("scope_ids", [])) <= skipped:
            continue
        row = copy.deepcopy(front)
        for name in ("requirement_ids", "obligation_refs"):
            if isinstance(row.get(name), list):
                row[name] = [rid for rid in row[name] if rid in remaining]
        if isinstance(row.get("requirement_source_refs"), dict):
            row["requirement_source_refs"] = {
                rid: value for rid, value in row["requirement_source_refs"].items()
                if rid in remaining}
        if row.get("requirement_ids"):
            fronts.append(row)
    active["material_fronts"] = fronts
    front_ids = {x["front_id"] for x in fronts}
    for scope in active["scope_proposals"]:
        scope["material_front_refs"] = [
            fid for fid in scope["material_front_refs"] if fid in front_ids]
        if not scope["material_front_refs"]:
            blocked("LOTES_COBERTURA_INCOMPLETA")
    if not active["scope_proposals"] or not active["requirements"]:
        blocked("LOTES_COBERTURA_INCOMPLETA")
    return active


_AREA_SUFFIX=re.compile(r"-(BACKEND|FRONTEND|DATA|CONTRATO|INFRA)\Z")


def _check_open_findings(folder: Path, lots: list) -> None:
    """CHG-0788: every open DEFECT of the reuse receipt's finding policy must
    land, with its file writable, in an implementing lot of its own area that
    carries a requirement of its rule. Lots are never edited here."""
    receipt=folder/"reuse_assessment.json"
    if receipt.is_symlink() or not receipt.is_file():
        return
    policy=json.loads(receipt.read_text("utf-8")).get("finding_policy")
    if policy is None:
        return
    def rule_of(rid):
        code=rid[4:] if isinstance(rid,str) and rid.startswith("REQ-") else rid
        return _AREA_SUFFIX.sub("",code) if isinstance(code,str) else None
    for defect in policy.get("open_defects",[]):
        if not any(lot.get("area")==defect["area"] and not lot.get("lot_kind")
                   and defect["file"] in lot.get("write_paths",[])
                   and any(rid=="REQ-"+defect["rule_code"] or rule_of(rid)==defect["rule_code"]
                           for rid in lot.get("requirement_ids",[]))
                   for lot in lots):
            blocked("REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE:"+defect["finding"])


def _data_visible_lots(folder: Path, lots: list, root: Path) -> list:
    """CHG-0795: a DATA lot of a reuse receipt with the schema index gets
    data_visible "V2" and data_prior_migrations: the base's versioned
    migrations older than the lot's own, plus the migrations of earlier DATA
    lots of this plan, in version order. Fixed here, at planning, so the
    generated visible commands regenerate byte for byte. A receipt without
    the schema index (every plan before CHG-0795) leaves the lots as they are."""
    receipt = folder/"reuse_assessment.json"
    if receipt.is_symlink() or not receipt.is_file():
        return lots
    try:
        indexed = "schema_index" in json.loads(receipt.read_text("utf-8"))
    except (OSError, ValueError):
        blocked("REUTILIZACION_INDETERMINADA")
    if not indexed or not any(lot.get("area") == "DATA" for lot in lots):
        return lots
    from pilot.orchestrator import atomize, schema_index
    migrations_root = atomize._migrations_root().rstrip("/")
    base = schema_index.migration_files(root, migrations_root)
    integrated = {rel for _, _, rel in base}
    def own(lot):
        """(version, migration, new): the lot's own new migration, or
        (CHG-0873) for a lot that only rewrites an integrated rollback U<n>
        (an open finding on it), that U's integrated migration V<n>."""
        paths = lot.get("write_paths", [])
        found = [p for p in paths
                 if p.startswith(migrations_root + "/")
                 and schema_index.MIGRATION.fullmatch(p[len(migrations_root) + 1:])]
        if len(found) == 1:
            return int(schema_index.MIGRATION.fullmatch(found[0][len(migrations_root) + 1:]).group(1)), found[0], True
        rollbacks = atomize._rollback_root().rstrip("/")
        undo = [p for p in paths if p.startswith(rollbacks + "/")
                and schema_index.ROLLBACK.fullmatch(p[len(rollbacks) + 1:])]
        migration = (migrations_root + "/V" + undo[0][len(rollbacks) + 2:]) if len(undo) == 1 else None
        if found or len(undo) != 1 or len(paths) != 1 or migration not in integrated:
            blocked("T3_DATA_CHAIN_INVALID")
        return int(schema_index.ROLLBACK.fullmatch(undo[0][len(rollbacks) + 1:]).group(1)), migration, False
    planned = sorted((version, rel) for version, rel, new in
                     (own(lot) for lot in lots if lot.get("area") == "DATA") if new)
    out = []
    for lot in lots:
        if lot.get("area") != "DATA":
            out.append(lot)
            continue
        version, migration, new = own(lot)
        prior = {v: rel for v, _, rel in base if v < version}
        for v, rel in planned:
            if v < version:
                if v in prior and prior[v] != rel:
                    blocked("T3_DATA_CHAIN_INVALID")
                prior[v] = rel
        # CHG-0871: new plans get "V3" (adds the Flyway restart visible);
        # lots already planned keep "V2" in their lots.json.
        out.append({**lot, "data_visible": "V3",
                    "data_prior_migrations": [prior[v] for v in sorted(prior)],
                    # CHG-0873: the integrated, read-only migration of a lot
                    # that only rewrites its rollback.
                    **({} if new else {"data_lot_migration": migration})})
    return out


# CHG-1321: only a request created after this moment (its request_meta.json
# date); every earlier plan is computed as it was.
OWN_CONTRACT_AFTER = "2026-12-31T23:59:59Z"


def _own_contract_links(fixture, lots, root, run, stored=None):
    """CHG-1321: a BACKEND or FRONTEND lot T2 linked to no contract (the
    request builds only one of the two areas, so there is no CONTRATO atom)
    names the contract of its own functional module when the base has it, with
    the same fields as a contract M2 reuses. ``validated_with`` says what was
    checked: that it is versioned and readable, not a skeleton (with one area
    there is none); T7 compares it with the ficha as any reused contract.

    A module without a versioned contract leaves the lot as it is: T7 decides
    (contract_ficha.lots_without_contract). ``stored``: the lots of a plan
    already written; one planned without these links is replayed without them."""
    import generate_chain
    from pilot.ux.visual_lot import request_date
    created=request_date(root,run)
    if not created or created<=OWN_CONTRACT_AFTER:
        return lots
    if stored is not None and not any(
            isinstance(row.get("contract_reuse"),dict)
            and row["contract_reuse"].get("validated_with")==generate_chain.OWN_CONTRACT
            for row in stored):
        return lots
    import baseline_artifact
    from pilot.orchestrator import atomize
    template=atomize._rules()["contract_lot"]["write_path"]   # of the active project
    out=copy.deepcopy(lots)
    for row in out:
        if row["area"] not in ("BACKEND","FRONTEND") or row.get("contract_context_ref"):
            continue
        modules={a.get("functional_module") for a in fixture["atoms"]
                 if a.get("area")==row["area"] and set(a["paths"])==set(row["write_paths"])}
        module=next(iter(modules)) if len(modules)==1 else None
        if not isinstance(module,str) or not module:
            continue
        path=template.format(module=module)
        state,data=baseline_artifact.versioned(root,path)
        if state==baseline_artifact.ABSENT:
            continue
        if state!=baseline_artifact.OK:
            blocked("T2_CONTRACT_EXISTENTE_INVALIDO:NO_VERSIONADA")
        _readable_contract(root,path)
        row["contract_context_ref"]=path
        row["contract_module"]=module
        row["contract_reuse"]={"path":path,"sha256":baseline_artifact.sha256(data),
                               "validated_with":generate_chain.OWN_CONTRACT}
    return out


def _contract_notices(root, run, package, lots, stored):
    """CHG-1321: the BACKEND lots whose operations have no single contract, for
    the plan and its report; a notice, never a stop. ``stored``: the plan
    already written, which keeps what it said (the contracts may have changed)."""
    from pilot.orchestrator import contract_ficha
    if stored is not None:
        rows=stored.get("contract_notices",[])
        ids={x["id"] for x in lots if x["area"]=="BACKEND"}
        if (not isinstance(rows,list) or any(
                not isinstance(r,dict) or set(r)!={"lot","operation","motive"} or r["lot"] not in ids
                or r["motive"] not in (contract_ficha.SIN_CONTRATO,contract_ficha.EN_VARIOS_CONTRATOS)
                or not isinstance(r["operation"],str) for r in rows)):
            blocked("LOTES_OUTPUT_DRIFT")
        return rows
    from pilot.ux.visual_lot import request_date
    created=request_date(root,run)
    if not created or created<=OWN_CONTRACT_AFTER:
        return []
    backend=[x for x in lots if x["area"] in ("BACKEND","CONTRATO")]
    return contract_ficha.plan_notices(
        contract_ficha.lots_without_contract(root,package,{"lots":backend},[]))


def _stored_lots(folder):
    """The lots of the plan already written for this request, or None."""
    file=folder/"lots.json"
    if file.is_symlink() or not file.is_file():
        return None
    try:
        return [x for x in json.loads(file.read_text("utf-8"))["lots"] if isinstance(x,dict)]
    except (OSError,ValueError,KeyError,TypeError):
        blocked("LOTES_OUTPUT_DRIFT")


def lots_deferred(items) -> list[dict]:
    """The deferred items as the lot plan lists them: identifiers only, ASCII.

    lots.json is hashed by two canonical forms (generate_chain writes UTF-8,
    CP3.6 escapes to ASCII), so it may carry no non-ASCII text: the topic and
    the reason stay in analysis.json, the decision packet, the brief and the
    builder's material. A non-ASCII identifier is left out here, never altered."""
    from analysis.host import deferred_items
    out = []
    for row in deferred_items.summary(items):
        if not row["code"].isascii():
            continue
        out.append({"code": row["code"],
                    "defined_by": row["defined_by"] if str(row["defined_by"]).isascii() else None,
                    "owner_decision_date": (row["owner_decision_date"]
                                            if str(row["owner_decision_date"]).isascii() else None),
                    "leaves_out": [x for x in row["leaves_out"] if x.isascii()],
                    "covers": [x for x in row["covers"] if isinstance(x, str) and x.isascii()]})
    return out


def plan(root: Path, run: str, *, a7_original=None, baseline_context=None) -> dict:
    from intake import SLUG, normalized_request_bytes
    if not isinstance(run,str) or not SLUG.fullmatch(run):
        blocked("LOTES_RUN_INVALIDO")
    folder=storage_path("requests_root", run, root=root)
    if folder.is_symlink():
        blocked("LOTES_RUTA_INVALIDA")
    generated = (folder/"atomized_inputs.json").is_file()
    inputs=[folder/name for name in ("request.md","analysis.json","state.json",
                                     "atomized_inputs.json" if generated else "planning_fixture.json")]
    if any(not p.is_file() or p.is_symlink() for p in inputs):
        blocked("LOTES_ENTRADA_FALTANTE")
        blocked("LOTES_ENTRADA_FALTANTE")
    request,analysis_raw,state_raw,fixture_raw=[p.read_bytes() for p in inputs]
    try:
        package=json.loads(analysis_raw)
        state=json.loads(state_raw)
        fixture=json.loads(fixture_raw)
    except (UnicodeError,ValueError):
        blocked("LOTES_JSON_INVALIDO")
    try:
        _, sha=validate(package,request)
    except IntakeBlocked as exc:
        blocked(str(exc))
    if (state.get("stage") not in ("INTAKE_ACCEPTED","LOTS_PLANNED") or
         state.get("request_sha256")!=sha or
         state.get("analysis_sha256")!=hashlib.sha256(canonical(package)).hexdigest()
         or state.get("pg01",{}).get("status")!="FIXTURE_UNATTESTED" or
         state.get("production_authority") is not False):
        blocked("LOTES_INTAKE_NO_ACEPTADO")
    virtual_atoms = [a for a in fixture.get("atoms", [])
                     if a.get("area") in ("CONTRATO", "INFRA")]
    virtual_ids = {a["atom_id"] for a in virtual_atoms}
    source_fixture = ({**fixture, "atoms": [
        {**a, "depends_on": [d for d in a["depends_on"] if d not in virtual_ids]}
        for a in fixture["atoms"] if a.get("area") not in ("CONTRATO", "INFRA")]}
        if virtual_atoms else fixture)
    # A complete read-only scope must not produce an empty phantom lot.
    # Verify its exact reuse receipt before excluding it from PG02-PG05.
    package_original=package
    package = _active_after_reuse(package, fixture, folder) if generated else package
    rows=_inputs(package,source_fixture)
    outputs=_source_chain(package,source_fixture,rows,sha,state)
    dsn=os.environ.get("SELECTOR_EXP_TEST_DSN","")
    if os.environ.get("SELECTOR_EXP_DISPOSABLE_DB")!="YES" or not dsn:
        blocked("SELECTOR_REQUIERE_ENTORNO")
    from urllib.parse import urlsplit,unquote
    parsed=urlsplit(dsn)
    if (parsed.scheme not in ("postgres","postgresql") or
        parsed.hostname not in ("localhost","127.0.0.1","::1") or
        not unquote(parsed.path.lstrip("/")).startswith("selector_exp_test_") or
        parsed.query or parsed.fragment):
        blocked("SELECTOR_REQUIERE_ENTORNO")
    try:
        lots,producer_hashes,assignments,currentness=_produce_lots(
            package,source_fixture,rows,outputs,dsn)
        lots=_t2_contract_lots(fixture,lots,root,run if generated else None)
        if generated:
            lots=_own_contract_links(fixture,lots,root,run,_stored_lots(folder))
        lots=_t3_infra_lots(package,fixture,lots)
        from affected_tests import with_affected_tests
        lots=with_affected_tests(root,run,lots)
        lots=_characterization_lots(package,folder,lots,root)
        lots=_reexamined_lots(folder,lots)
        if generated:
            lots=_data_visible_lots(folder,lots,root)
    except (OSError,RuntimeError):
        blocked("SELECTOR_REQUIERE_ENTORNO")
    if generated:
        _check_open_findings(folder,lots)
    document={"schema_version":"CP33_LOTS_CANDIDATE_V1","request_id":run,
        "request_sha256":sha,"analysis_sha256":state["analysis_sha256"],
        **({"atomized_inputs_sha256":digest(fixture)} if generated else {"planning_fixture_sha256":digest(fixture)}),
        "pg01_status":"FIXTURE_UNATTESTED",
        "producer_outputs_sha256":producer_hashes,
        "profile_assignments_sha256":assignments,
        "profile_currentness_sha256":currentness,
        "lots":lots,"topological_order":[lot["id"] for lot in lots],
        "production_authority":False,"handoff_allowed":False,
        "worker_invoked":False,"pg07_projection_status":"PENDING_ROLE_AND_SKILL_BINDING_CP3_4"}
    # Owner decision 14/12/2026: the plan lists what the ficha defers (no lot
    # carries it). Absent without a mark: historical plans replay unchanged.
    if package_original.get("deferred_items"):
        document["deferred"]=lots_deferred(package_original["deferred_items"])
    if generated:
        written=folder/"lots.json"
        if written.is_symlink():
            blocked("LOTES_OUTPUT_DRIFT")
        notices=_contract_notices(root,run,package_original,lots,
            json.loads(written.read_text("utf-8")) if written.exists() else None)
        if notices:
            document["contract_notices"]=notices
    # Preserve the exact already-produced PG05 exit, rather than only its
    # digest, in the existing plan. This does not rebind its target to the
    # historical intake predecessor or create a second planning registry.
    existing = folder/"lots.json"
    if existing.is_symlink():
        blocked("LOTES_OUTPUT_DRIFT")
    preserve = generated and (not existing.exists() or
        "pg06_source_inputs" in json.loads(existing.read_text("utf-8")))
    if preserve:
        old_sources=(json.loads(existing.read_text("utf-8")).get("pg06_source_inputs")
                     if existing.exists() else None)
        sources={
            "pg05_exit": outputs["PG05_EXIT"],
            "pg01_intake": state["pg01"],
            "production_authority": False,
            "currentness_binding_status": "PG01_CURRENTNESS_AUTHORITY_UNAVAILABLE",
        }
        # Legacy plan replay keeps exactly its original bytes. A replay never
        # consults a later API inventory, upgrades expired receipts, or fills
        # absent data in an already frozen plan.
        if (old_sources is not None and "packets" in old_sources) or (
                not existing.exists() and a7_original is not None):
            from pilot.orchestrator.pg06_baseline import compose_plan_inputs
            context=(old_sources["snapshot_context"] if old_sources is not None else baseline_context)
            try:
                sources=compose_plan_inputs(root,run,document,package_original,fixture,state["pg01"],
                    outputs["PG05_EXIT"],a7_original=a7_original,context=context,
                    packet_source_sha=old_sources.get("packet_source_sha") if old_sources else None)
            except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
                # A missing or inconsistent evidence source is diagnostic,
                # never a new functional gate on an otherwise valid plan.
                if a7_original is not None:
                    sources["a7_original"]=a7_original
                    from pilot.orchestrator.pg37_evidence import digest as evidence_digest
                    sources["a7_sha256"]=evidence_digest(a7_original)
                sources["snapshot_context"]=context
                sources["s1"]=fixture["target_binding"]["base_head_sha"]
                sources["composition_status"]="ORIGINAL_INPUTS_UNRESOLVED"
                sources["composition_reason"]=(str(exc) if str(exc).startswith("F1C_BASELINE_")
                                               else "SOURCE_INPUTS_UNRESOLVED")
        elif old_sources is not None and "composition_status" in old_sources:
            if "a7_original" in old_sources:
                sources["a7_original"]=old_sources["a7_original"]
                sources["a7_sha256"]=old_sources["a7_sha256"]
            for key in ("snapshot_context","s1"):
                if key in old_sources:
                    sources[key]=old_sources[key]
            sources["composition_status"]=old_sources["composition_status"]
            sources["composition_reason"]=old_sources["composition_reason"]
        document["pg06_source_inputs"]=sources
    # CHG-1047: a stored plan T7 split again (a lot whose context did not
    # fit) replays with the same split; a plan without one is unchanged.
    if existing.exists():
        from pilot.orchestrator import lot_split
        try:
            document=lot_split.reapply(document,json.loads(existing.read_text("utf-8")))
        except (lot_split.SplitBlocked,ValueError,KeyError,TypeError):
            blocked("LOTES_OUTPUT_DRIFT")
        lots=document["lots"]
    state_next=dict(state,stage="LOTS_PLANNED",lots_sha256=hashlib.sha256(canonical(document)).hexdigest(),
                    lot_count=len(lots),production_authority=False,
                    handoff_allowed=False,downstream_authorized=False,
                    pg01_consumer_verified=False)
    output=folder/"lots.json"
    future=canonical(document)
    if output.exists():
        if output.is_symlink() or output.read_bytes()!=future:
            blocked("LOTES_OUTPUT_DRIFT")
    if state["stage"]=="LOTS_PLANNED" and state_raw!=canonical(state_next):
        blocked("LOTES_STATE_DRIFT")
    if not output.exists():
        with output.open("xb") as f:
            f.write(future)
    next_bytes=canonical(state_next)
    if next_bytes!=state_raw:
        temp=folder/".state.cp33.tmp"
        if temp.exists() or temp.is_symlink():
            blocked("LOTES_STATE_TEMP_EXISTS")
        with temp.open("xb") as f:
            f.write(next_bytes)
        temp.replace(folder/"state.json")
    return document


def write_split(root: Path, run: str, splits: list, references: list = ()) -> dict:
    """CHG-1047: T7, for a NEW request whose plan it just wrote: the same plan
    with ``splits`` applied (lot_split.apply), and its state. Only the plan
    this T7 run wrote, before anything consumes it: a stored plan that is
    already split, or a state that is not LOTS_PLANNED for it, is refused."""
    from pilot.orchestrator import lot_split
    folder=storage_path("requests_root", run, root=root)
    output,state_file=folder/"lots.json",folder/"state.json"
    if any(p.is_symlink() or not p.is_file() for p in (output,state_file)):
        blocked("LOTES_ENTRADA_FALTANTE")
    stored=json.loads(output.read_text("utf-8"))
    state=json.loads(state_file.read_text("utf-8"))
    if ("context_split" in stored or state.get("stage")!="LOTS_PLANNED"
            or state.get("lots_sha256")!=hashlib.sha256(output.read_bytes()).hexdigest()):
        blocked("LOTES_REPARTO_NO_PERMITIDO")
    try:
        # CHG-1049: and the lots that read screen material by exact reference.
        document=lot_split.apply(stored,splits,list(references))
    except lot_split.SplitBlocked as exc:
        blocked(str(exc))
    future=canonical(document)
    state_next=dict(state,lots_sha256=hashlib.sha256(future).hexdigest(),lot_count=len(document["lots"]))
    output.write_bytes(future)
    state_file.write_bytes(canonical(state_next))
    return document


def main() -> int:
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--request-id",required=True)
    args=p.parse_args()
    try:
        output=plan(args.root,args.request_id)
    except (PlanningBlocked,IntakeBlocked,ValueError,KeyError,TypeError,IndexError) as exc:
        reason=str(exc) if isinstance(exc,(PlanningBlocked,IntakeBlocked)) else "SOURCE_CONTRACT_BLOCKED"
        print("LOTS_BLOCKED:"+reason,file=sys.stderr)
        return 1
    print("LOTS_PLANNED "+args.request_id+" "+str(len(output["lots"])))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
