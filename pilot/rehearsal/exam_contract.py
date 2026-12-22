#!/usr/bin/env python3
"""CHG-0931: rehearse "the exam keeps the contract of its request".

    exam_contract.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. In a
disposable shared clone of the tree (removed afterwards; the tree is never
written). Synthetic only: no exam, reference, oracle or holdout is read or
decrypted (rule 4). A synthetic FRONTEND request and lot (written in the
clone) on a real sandbox contract of another screen; fictitious data.

  publish   the side's publish_exam: check_api_contract on declared
            responses (conforming, a required field missing, a field the
            schema forbids, a value outside its pattern, an unknown status
            and operation), the v3 lint (raw fulfill, own server, helper
            without declaration) and check_derivation (a FRONTEND case citing
            only the rule, a case citing the contract, a case contradicting a
            contract value).
  t40       the side's exam_rehearsal on synthetic V3 references and
            oracles written to a temporary private folder: contract_notes
            for declared responses and for published exams read statically
            (literal fulfill, dynamic fulfill, no simulation), SOLO_REGLA,
            a V2 (legacy) reference, and derivation_failure on a contract
            value; plus whether any T40 output carries a case, route, method
            or status (t40_detail_free).
  foreign   (CHG-1081, sides that have it) a response for an operation of
            another contract that a rule of the synthetic ficha names:
            served by one contract (conforming and outside its schema), not
            named, named with no contract, served by two; publish and T40.
  wrap      the side's wrap of an exam without declaration equals the fixed
            preamble of convention v2 (published exams keep their bytes).
  canary    the static steps of the side's three examiner canaries (lint,
            trace, signal, derivation, contract), without running them.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).with_name("fixtures") / "exam_contract" / "cases.json"
TIMEOUT = 300

PROBE = r"""
import copy, json, sys, tempfile, types
from pathlib import Path
root = Path(sys.argv[1]); private = Path(sys.argv[2]); SPEC = json.loads(Path(sys.argv[3]).read_text("utf-8"))
sys.path[:0] = [str(root), str(root / "pilot/worker_v08"), str(root / "vendor/programming-agent/src")]
from pilot.orchestrator import publish_exam as pe
from pilot.orchestrator import exam_convention_v2 as v2
from pilot.config.project_config import storage_path
out = {}
plain = 'fail("SYN_CASE_ONE")\n'
out["wrap"] = {"unchanged_without_declaration": v2.wrap(plain) == v2.PREAMBLE.format(
    exit_map=json.dumps(v2.exit_map(plain), sort_keys=True), body=repr(plain), signal_sha256="0" * 64)}

def canaries():
    from pilot.orchestrator import exam_canary as ec
    seen = {}
    for name, canary in ec.CANARIES.items():
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            ec.write_request(data, canary)
            fx = ec.FIXTURES / name.lower()
            a = types.SimpleNamespace(task=canary["task"], request=canary["request"], script=fx / "exam.py",
                                      trace=fx / "trace.json", worktree=root, reference=Path(tmp),
                                      python=sys.executable, add_reference=False)
            try:
                script = a.script.read_text("utf-8")
                pe.lint_script(script)
                v2.lint(script)
                if hasattr(pe, "_api_contract"):
                    pe._api_contract().lint_api(script)
                wrapped = v2.wrap(script)
                trace, cases = pe._derivation().split_trace(json.loads(a.trace.read_text("utf-8")))
                pe.check_trace(script, trace, a.worktree, a.reference, a.request)
                pe.check_trace_lot(data, a.request, a.task, trace)
                pe.exam_signal(data, a.request, a.task, script, trace, a.worktree)
                pe.check_derivation(data, a, script, trace, cases, True)
                if hasattr(pe, "check_api_contract"):
                    pe.check_api_contract(data, a, script, True)
                seen[name] = "OK" + (" helper" if "lf_api_route" in wrapped else "")
            except pe.ExamBlocked as exc:
                seen[name] = str(exc)
            except Exception as exc:
                seen[name] = "ERROR:" + type(exc).__name__
    return seen

out["canary"] = canaries()
if not hasattr(pe, "check_api_contract"):
    out["publish"] = "ABSENT"
    out["t40"] = "ABSENT"
    print(json.dumps(out, ensure_ascii=False, sort_keys=True))
    raise SystemExit(0)

import exam_api_contract as api
import exam_rehearsal as rh
import native_exam_control as c
rh.API_PYTHON = sys.executable
request, task, lot = SPEC["request"], SPEC["task"], SPEC["lot"]
folder = storage_path("requests_root", root=root) / request
template = folder / "templates" / (task + ".task.json")
template.parent.mkdir(parents=True, exist_ok=True)
task_spec = {"write_path_patterns": lot["write_paths"], "acceptance_commands": []}
(folder / "lots.json").write_text(json.dumps({"lots": [lot]}), "utf-8")
(folder / "chain_plan.json").write_text(json.dumps({"request_id": request, "bindings": [{
    "lot_id": lot["id"], "task_name": task,
    "template_path": template.relative_to(root).as_posix()}]}), "utf-8")
template.write_text(json.dumps({"task_spec": task_spec}), "utf-8")
registration = storage_path("registrations_root", task + ".json", root=root)
registration.parent.mkdir(parents=True, exist_ok=True)
registration.write_text(json.dumps({"task_spec": task_spec}), "utf-8")
args = types.SimpleNamespace(request=request, task=task, worktree=root, reference=root, python=sys.executable)

def declared(name, row):
    body = copy.deepcopy(SPEC["good_body"])
    body.update(row.get("patch") or {})
    if row.get("drop"):
        body.pop(row["drop"])
    entry = {"operation": row.get("operation", SPEC["operation"]), "status": row["status"], "body": body}
    return "LF_API_RESPONSES = " + repr({name: entry}) + "\n" + 'fail("SYN_CASE_ONE")\n'

publish = {}
for name, row in SPEC["responses"].items():
    script = declared(name, row)
    try:
        pe.check_api_contract(root, args, script, True)
        publish["api_" + name] = "PASS"
    except pe.ExamBlocked as exc:
        publish["api_" + name] = str(exc)
def lint_gate(script, published):
    # The side's v3 lint as publish_exam runs it (new exams only, CHG-0931).
    if hasattr(pe, "lint_api_simulation"):
        pe.lint_api_simulation(types.SimpleNamespace(add_reference=published), script, True)
    elif not published:
        api.lint_api(script)

for name, script in SPEC["lint"].items():
    try:
        lint_gate(script, False)
        publish["lint_" + name] = "PASS"
    except (api.ApiContractError, pe.ExamBlocked) as exc:
        publish["lint_" + name] = str(exc)
try:   # an exam already published that writes its simulation as text keeps its rules
    lint_gate(SPEC["lint"]["simulation_as_text"], True)
    publish["lint_published_simulation_as_text"] = "PASS"
except (api.ApiContractError, pe.ExamBlocked) as exc:
    publish["lint_published_simulation_as_text"] = str(exc)
part = SPEC["schema_part"]
derivations = {
    "solo_regla": {"derived_from": [SPEC["rule"]], "expects": {}},
    "cites_contract": {"derived_from": [part, SPEC["rule"]], "expects": {part: "1500.00"}},
    "contradicts_contract": {"derived_from": [part], "expects": {part: "1500"}},
}
for name, case in derivations.items():
    try:
        rows = pe.check_derivation(root, args, plain, {"SYN_CASE_ONE": SPEC["rule"]},
                                   {"SYN_CASE_ONE": case}, True)
        publish["derivation_" + name] = "DERIVED:" + ",".join(sorted(rows))
    except pe.ExamBlocked as exc:
        publish["derivation_" + name] = str(exc)
out["publish"] = publish

def reference(path, body, derivation, schema=None):
    path.mkdir(parents=True)
    oracle = {"commands": [{"argv": ["lf-python", "-I", "-c", v2.wrap(body)]}]}
    (path / "holdout.oracle.json").write_text(json.dumps(oracle), "utf-8")
    value = {"schema_version": schema or c.SCHEMA_V3, "task": task, "holdout_sha256": "0" * 64,
             "patch": "--- a/x\n+++ b/x\n", "signal": {k: None for k in derivation}}
    if value["schema_version"] == c.SCHEMA_V3:
        value["derivation"] = derivation
    (path / "reference.json").write_text(json.dumps(value), "utf-8")
    return path

cites = {"64": {"kind": "contract", "derived_from": [part], "expects": {}}}
t40 = {}
for name, row in SPEC["responses"].items():
    folder_name = reference(private / ("api_" + name), declared(name, row), cites)
    t40["notes_api_" + name] = rh.contract_notes(root, task, folder_name, "0" * 64, task_spec, root).strip()
for name, script in SPEC["published"].items():
    folder_name = reference(private / ("pub_" + name), script, cites)
    t40["notes_published_" + name] = rh.contract_notes(root, task, folder_name, "0" * 64, task_spec, root).strip()
rule_only = {"64": {"kind": "rule", "derived_from": [SPEC["rule"]], "expects": {}}}
t40["notes_solo_regla"] = rh.contract_notes(root, task, reference(private / "solo", plain, rule_only),
                                            "0" * 64, task_spec, root).strip()
t40["notes_legacy_v2"] = rh.contract_notes(root, task, reference(private / "legacy", plain, cites, c.SCHEMA_V2),
                                           "0" * 64, task_spec, root).strip() or "SIN_NOTA"
for name in ("cites_contract", "contradicts_contract"):
    case = derivations[name]
    row = {"64": {"kind": "rule", "derived_from": case["derived_from"], "expects": case["expects"]}}
    failure, legacy = rh.derivation_failure(root, root, task, reference(private / ("der_" + name), plain, row),
                                            "0" * 64, task_spec, root, "")
    t40["derivation_" + name] = failure or ("LEGACY" if legacy else "DERIVED")
if hasattr(api, "named_operations") and SPEC.get("foreign"):
    # CHG-1081: an operation another contract serves, named by a rule of the ficha
    fx = SPEC["foreign"]
    analysis = folder / "analysis.json"
    analysis.write_text(json.dumps({"applicable_rules": [{"rule_id": SPEC["rule"].split(":", 1)[1],
                                                          "valor_config": {"first_call": fx["named"]}}]}), "utf-8")
    copy_to = root / fx["copy"]["as"]
    for name, row in fx["cases"].items():
        if row.get("copy"):
            copy_to.write_bytes((root / fx["copy"]["from"]).read_bytes())
        entry = {k: row[k] for k in ("operation", "status", "body")}
        script = "LF_API_RESPONSES = " + repr({name: entry}) + "\n" + plain
        try:
            pe.check_api_contract(root, args, script, True)
            publish["foreign_" + name] = "PASS"
        except pe.ExamBlocked as exc:
            publish["foreign_" + name] = str(exc)
        if name in ("named_one_contract", "named_no_contract"):
            t40["notes_foreign_" + name] = rh.contract_notes(
                root, task, reference(private / ("foreign_" + name), script, cites), "0" * 64, task_spec,
                root).strip()
        copy_to.unlink(missing_ok=True)
    analysis.unlink()
t40["detail_free"] = not any(secret in str(value) for value in t40.values() for secret in SPEC["secrets"])
out["t40"] = t40
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    with tempfile.TemporaryDirectory(prefix="lf-exam-contract-") as tmp:
        work = Path(tmp)
        repo = work / "repo"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
        (work / "private").mkdir()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_"))}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        done = subprocess.run([sys.executable, "-c", PROBE, str(repo), str(work / "private"), str(FIXTURE)],
                              cwd=repo, env=env, capture_output=True, text=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL)
        try:
            seen = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            seen = {"error": (done.stderr or "")[-400:]}
        shutil.rmtree(repo, ignore_errors=True)
    facts = {}
    for side in ("publish", "t40", "wrap", "canary"):
        value = seen.get(side)
        if isinstance(value, dict):
            facts.update({f"{side}_{k}": v for k, v in value.items()})
        else:
            facts[side] = value if value is not None else "ERROR"
    if "error" in seen:
        facts["error"] = seen["error"]
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_CONTRACT_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden
        facts = {"status": "REHEARSAL_CONTRACT_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
