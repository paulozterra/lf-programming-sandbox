#!/usr/bin/env python3
"""TEMPORARY (CHG-0795 rehearsal; removed with its workflow before the merge).
Log and step summary only. Never pushes, opens PRs or issues, uploads
artifacts or calls the GitHub API (GH_TOKEN/GITHUB_TOKEN are removed from
every T7 run). Everything runs in throwaway local clones under $RUNNER_TEMP.

Phase `plan` (disposable selector of prepare_selector.sh on 127.0.0.1:5432):
  1. T7 of a DATA request (text of req-1005, free id) at the req-619 moment
     (V1 integrated, its CP3.6 registry entry not yet written), on main code
     and on this PR: main plans BUILD_NEW, the PR an EXTEND of the module with
     a new V2/U2, the V2 lot fields and the chained visibles; the
     REGISTRO_DATA_PENDIENTE notice is printed and T7 still plans. The same
     text with the current registry (V3 below) keeps req-391's DATA rules
     REUSE_AS_IS. A new module (in process) stays BUILD_NEW with its V/U.
  2. Old receipts (no schema_index): T7 replay of every planned request on
     main and on this PR, outcomes equal and files byte-identical (req-391
     and req-619 and their DATA templates included).
  3. V3 (text of req-1005, the login screen with its current fiche): lots.json, chain_plan and
     templates identical on main and on this PR.
  4. Simulated registration (register_task_context, persist=False).
  A1. auto_integrate.verify_generated_content (read only, fake API serving
     the PR clone's files) from trusted main code and from this PR's code on
     the DATA V2 output; PG-06 lot validators (_solution_lots, composition).
  A3. PG-06 reproduce_sources of the new receipt with schema_index.
Phase `visibles` (examiner_env.sh's disposable PostgreSQL):
  5. The DATA V2 visibles of the registered lot: valid extension in both
     orders without a reset in between; recreation -> T3_DATA_OBJECT_RECREATED;
     partial rollback; a new module; the guard on another database and over
     a Unix socket (fails closed); main's legacy commands for comparison.
  6. DATA canary as generated today and with the V2 commands.
  7. CHG-0788: test_t7_open_findings.py unchanged plus the combined case.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
sys.path.insert(0, str(ROOT))
from pilot.config.project_config import repo_storage  # noqa: E402
RUNS = repo_storage()["requests_root"].rstrip("/")
PLANS = repo_storage()["chain_plans_root"].rstrip("/")
TEMP = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "chg0795"
STATE = TEMP / "state.json"
V3 = "req-990010"
DATA_REQ = "req-990011"
SOURCE = "req-1005"
MIGRATIONS = "apps/time-service/src/main/resources/db/migration"
ROLLBACKS = "apps/time-service/src/main/resources/db/rollback"
V1 = MIGRATIONS + "/V1__sbx_b2b_login.sql"
OLD = ["req-175", "req-180", "req-186", "req-275", "req-286", "req-391", "req-619",
       "req-652", "req-825", "req-973", "req-1005"]
SUMMARY: list[str] = []
MAIN = HEAD = ""
LF_PYTHON = shutil.which("lf-python") or "/usr/local/bin/lf-python"


def sh(*argv, cwd=ROOT, check=True, env=None, timeout=900, text=True):
    done = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=text, env=env, timeout=timeout)
    if check and done.returncode != 0:
        raise RuntimeError(" ".join(map(str, argv)) + "\n" + str(done.stderr)[-2000:])
    return done


def git(*argv, cwd=ROOT, check=True):
    return sh("git", *argv, cwd=cwd, check=check).stdout.strip()


def log(title, value):
    print("CHG0795_REHEARSAL " + title + " " + json.dumps(value, sort_keys=True, ensure_ascii=False),
          flush=True)


def section(title, rows):
    SUMMARY.append("### " + title + "\n\n" + "\n".join(f"- {k}: `{v}`" for k, v in rows.items()) + "\n")


def sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def clone(name: str, ref: str) -> Path:
    dest = TEMP / name
    shutil.rmtree(dest, ignore_errors=True)
    sh("git", "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(dest))
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach", ref, cwd=dest)
    git("remote", "set-url", "origin", "https://github.com/paulozterra/lf-programming-sandbox.git", cwd=dest)
    git("update-ref", "refs/remotes/origin/main", ref, cwd=dest)
    git("update-ref", "refs/heads/main", ref, cwd=dest)
    return dest


def commit(dest: Path, message: str) -> str:
    git("add", "-A", cwd=dest)
    git("-c", "user.name=chg0795-rehearsal", "-c", "user.email=chg0795-rehearsal@example.invalid",
        "commit", "-q", "--allow-empty", "-m", message, cwd=dest)
    return git("rev-parse", "HEAD", cwd=dest)


def clean_env():
    return {k: v for k, v in os.environ.items()
            if k not in ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_STEP_SUMMARY")}


def t7(dest: Path, req: str, base: str) -> dict:
    done = sh(sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
              "--root", ".", "--request-id", req, "--base-head-sha", base,
              cwd=dest, check=False, env=clean_env(), timeout=900)
    blocked = [l for l in done.stderr.splitlines() if l.startswith("T7_BLOCKED:")]
    if done.returncode == 0:
        outcome = json.loads(done.stdout.strip().splitlines()[-1]).get("status")
    elif blocked:
        outcome = blocked[-1]
    else:
        outcome = "ERROR:" + (done.stderr.strip().splitlines() or ["?"])[-1][:200]
    notes = [l for l in done.stderr.splitlines() if l.startswith("T7_SCHEMA_INDEX:")]
    if done.returncode != 0:
        log("T7_STDERR_TAIL " + req + " " + dest.name,
            [l for l in done.stderr.splitlines() if not l.startswith(("T7_FINDING_POLICY:",
                                                                     "RULE_COVERAGE_SHADOW:"))][-12:])
    return {"outcome": outcome, "notes": notes, "returncode": done.returncode}


def new_request(dest: Path, req: str):
    folder = dest / RUNS / req
    folder.mkdir(parents=True)
    for name in ("request.md", "request_meta.json"):
        (folder / name).write_bytes(subprocess.run(["git", "show", f"{MAIN}:{RUNS}/{SOURCE}/{name}"],
                                                   cwd=ROOT, capture_output=True, check=True).stdout)


def generated(dest: Path, req: str) -> dict:
    folder = dest / RUNS / req
    files = {name: sha(folder / name) for name in
             ("analysis.json", "ANALYSIS_REPORT.md", "reuse_assessment.json", "atomized_inputs.json",
              "lots.json", "state.json")}
    files["chain_plan"] = sha(dest / PLANS / (req + ".json"))
    templates = folder / "templates"
    files["templates"] = ({p.name: sha(p) for p in sorted(templates.glob("*.json"))}
                          if templates.is_dir() else None)
    return files


def load(dest: Path, rel: str):
    path = dest / rel
    return json.loads(path.read_text("utf-8")) if path.is_file() else None


def data_rows(reuse):
    return {r["requirement_id"]: [r["decision"], r.get("evidence", {}).get("kind"), r.get("reason"),
                                  [c.get("path") for c in r.get("reuse_context", [])]]
            for r in (reuse or {}).get("obligations", []) if "-DATA-" in r["requirement_id"]
            and not r["requirement_id"].endswith("-BACKEND")}


# ------------------------------------------------------------------ 3. V3 (+ 1b)

def normalized(dest: Path, rel: str):
    """sha256 of a generated file with the base commit replaced: main and the
    PR plan from different base commits by construction."""
    path = dest / rel
    if not path.is_file():
        return None
    text = path.read_text("utf-8").replace(MAIN, "<BASE>").replace(HEAD, "<BASE>")
    return hashlib.sha256(text.encode()).hexdigest()


def differing_keys(a: Path, b: Path, rel: str):
    left, right = load(a, rel), load(b, rel)
    if not isinstance(left, dict) or not isinstance(right, dict):
        return None
    dump = lambda v: json.dumps(v, sort_keys=True).replace(MAIN, "<BASE>").replace(HEAD, "<BASE>")
    return sorted(k for k in set(left) | set(right) if dump(left.get(k)) != dump(right.get(k)))


def deep_diff(a, b, path="$", out=None, limit=40):
    """JSON paths where two documents differ (values truncated), base sha normalized."""
    out = [] if out is None else out
    norm = lambda v: v.replace(MAIN, "<BASE>").replace(HEAD, "<BASE>") if isinstance(v, str) else v
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            deep_diff(a.get(k), b.get(k), f"{path}.{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            deep_diff(x, y, f"{path}[{i}]", out, limit)
    elif norm(a) != norm(b):
        out.append([path, str(norm(a))[:160], str(norm(b))[:160]])
    return out


def rehearsal_v3():
    views = {}
    dests = {}
    for mode, ref in (("MAIN", MAIN), ("PR", HEAD)):
        dest = clone("v3-" + mode.lower(), ref)
        new_request(dest, V3)
        run = t7(dest, V3, ref)
        lots = load(dest, f"{RUNS}/{V3}/lots.json")
        dests[mode] = dest
        views[mode] = {"outcome": run["outcome"], "notes": run["notes"], "files": generated(dest, V3),
                       "areas": [l["area"] for l in (lots or {}).get("lots", [])],
                       "data_fields": [k for l in (lots or {}).get("lots", []) for k in l
                                       if k.startswith("data_")],
                       "reuse": load(dest, f"{RUNS}/{V3}/reuse_assessment.json")}
    main, pr = views["MAIN"], views["PR"]
    reuse_pr = dict(pr["reuse"] or {})
    schema_key = reuse_pr.pop("schema_index", None)
    dump = lambda v: json.dumps(v, sort_keys=True).replace(MAIN, "<BASE>").replace(HEAD, "<BASE>")
    same = {}
    for rel in ("lots.json", "analysis.json", "ANALYSIS_REPORT.md", "atomized_inputs.json", "state.json"):
        same[rel] = normalized(dests["MAIN"], f"{RUNS}/{V3}/{rel}") == normalized(dests["PR"], f"{RUNS}/{V3}/{rel}")
    same["chain_plan"] = normalized(dests["MAIN"], f"{PLANS}/{V3}.json") == normalized(dests["PR"], f"{PLANS}/{V3}.json")
    result = {
        "outcome": [main["outcome"], pr["outcome"]],
        "identical with the base sha normalized": same,
        "bytes identical (raw)": {"lots.json": main["files"]["lots.json"] == pr["files"]["lots.json"],
                                  "chain_plan": main["files"]["chain_plan"] == pr["files"]["chain_plan"]},
        "differing keys lots.json": differing_keys(dests["MAIN"], dests["PR"], f"{RUNS}/{V3}/lots.json"),
        "differing keys chain_plan": differing_keys(dests["MAIN"], dests["PR"], f"{PLANS}/{V3}.json"),
        "differing keys analysis.json": differing_keys(dests["MAIN"], dests["PR"], f"{RUNS}/{V3}/analysis.json"),
        "non-hash differences (analysis, lots, chain_plan)": [
            [d for d in deep_diff(load(dests["MAIN"], rel), load(dests["PR"], rel), limit=100000)
             if not any(t in d[0].lower() for t in ("sha256", "_ref", "fingerprint", "evidence_refs",
                                                     "source_refs"))]
            for rel in (f"{RUNS}/{V3}/analysis.json", f"{RUNS}/{V3}/lots.json", f"{PLANS}/{V3}.json")],
        "deep diff analysis.json (main, PR)": deep_diff(load(dests["MAIN"], f"{RUNS}/{V3}/analysis.json"),
                                                        load(dests["PR"], f"{RUNS}/{V3}/analysis.json")),
        "deep diff lots.json (main, PR)": deep_diff(load(dests["MAIN"], f"{RUNS}/{V3}/lots.json"),
                                                    load(dests["PR"], f"{RUNS}/{V3}/lots.json")),
        "templates_identical": main["files"]["templates"] == pr["files"]["templates"],
        "reuse_identical_but_schema_key": dump(reuse_pr) == dump(main["reuse"]),
        "schema_key": schema_key, "notes_pr": pr["notes"],
        "areas": pr["areas"], "data_lot": "DATA" in pr["areas"], "data_fields": pr["data_fields"],
        "data_rows_pr (1b: req-391 rules by registry)": data_rows(pr["reuse"])}
    log("V3", result)
    section("1b y 3. V3 simulado (texto de req-1005, " + V3 + "), main frente al PR", result)


# ------------------------------------------------------------------ 1a, 4, A1, A3. DATA lot

def strip_v1_registry(dest: Path) -> str:
    """The req-619 moment: V1 integrated, its CP3.6 registry entry not yet written."""
    path = dest / "pilot/registry/implemented.json"
    registry = json.loads(path.read_text("utf-8"))
    registry["entries"] = [e for e in registry["entries"]
                           if not any(f.get("path") == V1 for f in e.get("files", []))]
    path.write_text(json.dumps(registry, indent=2, ensure_ascii=False) + "\n", "utf-8")
    base = commit(dest, "rehearsal: V1 registry entry not yet written")
    # This commit is the clone's main (lot_preflight.base_tree requires the
    # task base to be an ancestor of origin/main).
    git("update-ref", "refs/remotes/origin/main", base, cwd=dest)
    git("update-ref", "refs/heads/main", base, cwd=dest)
    return base


def data_lot_view(dest: Path, req: str) -> dict:
    lots = load(dest, f"{RUNS}/{req}/lots.json") or {"lots": []}
    plan = load(dest, f"{PLANS}/{req}.json") or {"bindings": []}
    reuse = load(dest, f"{RUNS}/{req}/reuse_assessment.json")
    view = {"rows": data_rows(reuse), "schema_index": (reuse or {}).get("schema_index"),
            "composition": (lots.get("pg06_source_inputs") or {}).get("composition_status"),
            "composition_reason": (lots.get("pg06_source_inputs") or {}).get("composition_reason")}
    for lot in lots["lots"]:
        if lot["area"] != "DATA":
            continue
        binding = next(b for b in plan["bindings"] if b["lot_id"] == lot["id"])
        template = load(dest, binding["template_path"])["task_spec"]
        view["lot"] = {"id": lot["id"], "task": binding["task_name"], "write_paths": lot["write_paths"],
                       "data_visible": lot.get("data_visible"),
                       "data_prior_migrations": lot.get("data_prior_migrations"),
                       "template_path": binding["template_path"],
                       "context": template["context_path_patterns"],
                       "acceptance": [[c["name"], c["argv"]] for c in template["acceptance_commands"]]}
    return view


def rehearsal_data():
    views, dests, bases = {}, {}, {}
    for mode, ref in (("MAIN", MAIN), ("PR", HEAD)):
        dest = clone("data-" + mode.lower(), ref)
        strip_v1_registry(dest)
        # As in production, the request is on main before T7 plans on it.
        new_request(dest, DATA_REQ)
        base = commit(dest, "rehearsal: request on main")
        git("update-ref", "refs/remotes/origin/main", base, cwd=dest)
        git("update-ref", "refs/heads/main", base, cwd=dest)
        run = t7(dest, DATA_REQ, base)
        views[mode] = {"outcome": run["outcome"], "notes": run["notes"], **data_lot_view(dest, DATA_REQ)}
        dests[mode], bases[mode] = dest, base
        log("DATA_LOT " + mode, views[mode])
    lines = ["### 1a. Lote DATA (texto de req-1005 en el momento req-619: V1 integrada sin registro)", ""]
    for mode in ("MAIN", "PR"):
        v = views[mode]
        lines += [f"**{mode}**: T7 `{v['outcome']}`; avisos `{v['notes']}`; schema_index `{v['schema_index']}`;"
                  f" composición PG-06 `{v['composition']}` `{v['composition_reason']}`", "",
                  "| Requisito | Decisión | Evidencia | Motivo | Contexto |", "|---|---|---|---|---|"]
        lines += [f"| {rid} | {d} | {k} | {r} | {'<br>'.join(c)} |"
                  for rid, (d, k, r, c) in sorted(v["rows"].items())]
        if "lot" in v:
            lot = v["lot"]
            lines += ["", f"Lote DATA `{lot['id']}`: escribe {lot['write_paths']}; data_visible "
                      f"`{lot['data_visible']}`; previas `{lot['data_prior_migrations']}`", "",
                      "| Visible | argv |", "|---|---|"]
            lines += [f"| {n} | `{' '.join(a)}` |" for n, a in lot["acceptance"]]
        lines.append("")
    SUMMARY.append("\n".join(lines))
    state = {"views": views, "dests": {k: str(v) for k, v in dests.items()}}
    if "lot" in views["PR"]:
        # The Worker registers a lot after the T7 PR is merged: the T7 output
        # is committed and becomes the clone's main.
        merged = TEMP / "data-pr-merged"
        shutil.rmtree(merged, ignore_errors=True)
        shutil.copytree(dests["PR"], merged, symlinks=True)
        after = commit(merged, "rehearsal: T7 output merged")
        git("update-ref", "refs/remotes/origin/main", after, cwd=merged)
        git("update-ref", "refs/heads/main", after, cwd=merged)
        state["registration"] = rehearsal_registration(merged, views["PR"]["lot"])
    # A1 and A3 on the PR's output, and on main's output as the control.
    for mode in ("PR", "MAIN"):
        if "lot" in views[mode]:
            rehearsal_verify_generated(dests[mode], mode, bases[mode])
            rehearsal_pg06(dests[mode], bases[mode], mode)
    rehearsal_new_module(dests["PR"])
    STATE.write_text(json.dumps(state, sort_keys=True), "utf-8")


def rehearsal_registration(dest: Path, lot: dict) -> dict:
    code = r'''
import json, sys
from pathlib import Path
dest = Path(sys.argv[1]); lot = json.loads(sys.argv[2])
sys.path[:0] = [str(dest), str(dest / "pilot/worker_v08"), str(dest / "pilot/orchestrator"),
                str(dest / "vendor/programming-agent/src")]
from register_task_context import register
from t4_admission import examinable_requirements
from programming_agent_runner.hashutil import source_snapshot_sha256
import subprocess
lots = json.loads((dest / sys.argv[3]).read_text("utf-8"))
full = next(l for l in lots["lots"] if l["id"] == lot["id"])
template = json.loads((dest / lot["template_path"]).read_text("utf-8"))
spec = template["task_spec"]
spec["base_head_sha"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
spec["source_snapshot_sha256"] = source_snapshot_sha256(dest)
output, artifacts = register(template, project="lf_java", area="DATA",
                             lot_paths=sorted(full["write_paths"]), task_name=lot["task"],
                             budget=spec.get("max_context_bytes", 240000), root=dest, persist=False,
                             requirement_ids=examinable_requirements(full))
enriched = output["task_spec"]
print(json.dumps({"task": lot["task"], "write": enriched["write_path_patterns"],
                  "context": enriched["context_path_patterns"],
                  "acceptance_commands": enriched["acceptance_commands"],
                  "artifacts": sorted(artifacts)}))
'''
    done = sh(sys.executable, "-c", code, str(dest), json.dumps(lot), f"{RUNS}/{DATA_REQ}/lots.json",
              cwd=dest, env=clean_env())
    result = json.loads(done.stdout.strip().splitlines()[-1])
    shown = {**result, "acceptance_commands": [[c["name"], c["argv"]] for c in result["acceptance_commands"]]}
    log("REGISTRATION", shown)
    section("4. Registro simulado del lote DATA del PR (persist=False)", shown)
    return result


VERIFY = r'''
import base64, json, sys
from pathlib import Path
trusted, candidate, slug = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path[:0] = [str(trusted), str(trusted / "pilot")]
import auto_integrate
paths = json.loads(sys.argv[4])
class Api:
    def request(self, method, route):
        assert method == "GET" and route.startswith("/contents/"), route
        rel = route[len("/contents/"):].split("?ref=")[0]
        raw = (candidate / rel).read_bytes()
        return {"type": "file", "encoding": "base64", "size": len(raw),
                "content": base64.b64encode(raw).decode()}
    def pages(self, *a, **k):
        raise AssertionError("no listing")
main = __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], cwd=trusted, text=True).strip()
pr = {"number": 0, "head": {"sha": "f" * 40, "ref": "lf/t7/" + main[:12] + "-" + slug}}
try:
    auto_integrate.verify_generated_content(Api(), pr, paths, "generated-t7")
    print(json.dumps({"status": "PASS"}))
except auto_integrate.PolicyBlocked as exc:
    # Diagnostic only: which check of the (unchanged) auto_integrate blocked,
    # and for the analysis check, where the regeneration differs.
    tb, lines = exc.__traceback__, []
    while tb is not None:
        if tb.tb_frame.f_code.co_filename.endswith("auto_integrate.py"):
            lines.append([tb.tb_frame.f_code.co_name, tb.tb_lineno])
        tb = tb.tb_next
    out = {"status": "BLOCKED", "reason": str(exc), "blocked_at": lines}
    try:
        import tempfile
        from analysis.host.request_catalog import resolve
        from analysis.host.run_a1_a9_fixture import run_f4
        from pilot.orchestrator.reuse_assessment import collect_findings, finding_areas
        original = (trusted / "pilot/runs" / slug / "request.md").read_bytes()
        _, fixture = resolve(trusted, original)
        policy = json.loads((candidate / "pilot/runs" / slug / "reuse_assessment.json").read_text("utf-8")).get(
            "finding_policy")
        collected = collect_findings(trusted, policy["cutoff_commit"], slug) if policy else None
        out["finding_policy_cutoff"] = (policy or {}).get("cutoff_commit")
        with tempfile.TemporaryDirectory() as temp:
            staging = Path(temp) / "pilot/runs" / slug
            staging.mkdir(parents=True)
            (staging / "request.md").write_bytes(original)
            run_f4(Path(temp), slug=slug, fixtures=fixture, finding_areas=finding_areas(collected))
            expected = json.loads((staging / "analysis.json").read_text("utf-8"))
        got = json.loads((candidate / "pilot/runs" / slug / "analysis.json").read_text("utf-8"))
        diff = []
        def walk(a, b, path):
            if len(diff) >= 15:
                return
            if isinstance(a, dict) and isinstance(b, dict):
                for k in sorted(set(a) | set(b)):
                    walk(a.get(k), b.get(k), path + "." + k)
            elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
                for i, (x, y) in enumerate(zip(a, b)):
                    walk(x, y, f"{path}[{i}]")
            elif a != b:
                diff.append([path, str(a)[:120], str(b)[:120]])
        walk(expected, got, "$")
        out["analysis_diff (regenerated, candidate)"] = diff
        out["analysis_bytes_equal"] = (candidate / "pilot/runs" / slug / "analysis.json").read_bytes() ==             json.dumps(expected).encode() or None
    except Exception as err:
        out["diagnostic_error"] = repr(err)[:300]
    print(json.dumps(out))
'''


def rehearsal_verify_generated(candidate: Path, mode: str, base: str):
    """A1: read-only check of the T7 output with the pinned auto_integrate,
    run from the trusted main the output was generated on (T7 binds an
    analysis to that exact main: the branch is lf/t7/<main[:12]>-...). For the
    PR that main holds this PR's code, as after its merge; auto_integrate.py
    there is byte-identical to main's (sha256 below)."""
    trusted = TEMP / ("trusted-" + mode.lower())
    shutil.rmtree(trusted, ignore_errors=True)
    sh("git", "clone", "-q", "--shared", "--no-checkout", str(candidate), str(trusted))
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach", base, cwd=trusted)
    # The analysis names the repository from origin (evidence_refs), as T7's clone.
    git("remote", "set-url", "origin", "https://github.com/paulozterra/lf-programming-sandbox.git", cwd=trusted)
    label = mode + " (main de confianza = base " + base[:12] + ")"
    paths = sorted(str(p.relative_to(candidate).as_posix()) for p in (candidate / RUNS / DATA_REQ).rglob("*")
                   if p.is_file() and p.name not in ("request.md", "request_meta.json"))
    done = sh(sys.executable, "-c", VERIFY, str(trusted), str(candidate), DATA_REQ, json.dumps(paths),
              cwd=trusted, env=clean_env(), check=False)
    result = (json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 and done.stdout.strip()
              else {"status": "ERROR", "stderr": done.stderr[-1500:]})
    result["auto_integrate_sha256"] = sha(trusted / "pilot/auto_integrate.py")
    result["auto_integrate_equals_main"] = result["auto_integrate_sha256"] == sha(ROOT / "pilot/auto_integrate.py")         and sh("git", "diff", "--quiet", MAIN, HEAD, "--", "pilot/auto_integrate.py", check=False).returncode == 0
    result["paths"] = len(paths)
    log("VERIFY_GENERATED " + label, result)
    section("A1. verify_generated_content sobre la salida DATA V2, con " + label, result)


PG06 = r'''
import json, sys
from pathlib import Path
root, request, seal, base = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
sys.path[:0] = [str(root), str(root / "pilot/orchestrator")]
from pilot.orchestrator import pg06_baseline as pg
prefix = sys.argv[5]
lots = json.loads((root / prefix / "lots.json").read_text("utf-8"))
package = json.loads((root / prefix / "analysis.json").read_text("utf-8"))
out = {}
try:
    pg05 = (lots.get("pg06_source_inputs") or {}).get("pg05_exit")
    out["solution_lots"] = sorted(pg._solution_lots(lots["lots"], pg05)) if pg05 else "NO_PG05_EXIT"
except SystemExit as exc:
    out["solution_lots"] = "FAIL:" + str(exc)
except Exception as exc:
    out["solution_lots"] = "FAIL:" + repr(exc)[:300]
try:
    pg.reproduce_sources(root, request, seal, base, lots, package, source_root=root)
    out["reproduce_sources"] = "PASS"
except SystemExit as exc:
    out["reproduce_sources"] = "FAIL:" + str(exc)
except Exception as exc:
    out["reproduce_sources"] = "FAIL:" + repr(exc)[:300]
print(json.dumps(out))
'''


def rehearsal_pg06(dest: Path, base: str, mode: str):
    """A3 and the PG-06 lot validators on the new receipt with schema_index."""
    work = TEMP / ("pg06-" + mode.lower())
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(dest, work, symlinks=True)
    seal = commit(work, "rehearsal: sealed T7 output with schema_index")
    done = sh(sys.executable, "-c", PG06, str(work), DATA_REQ, seal, base, f"{RUNS}/{DATA_REQ}",
              cwd=work, env=clean_env(), check=False)
    result = (json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip()
              else {"status": "ERROR", "stderr": done.stderr[-1500:]})
    result["schema_index"] = (load(work, f"{RUNS}/{DATA_REQ}/reuse_assessment.json") or {}).get("schema_index")
    log("PG06 " + mode, result)
    section("A3. PG-06 (" + mode + "): replay del recibo y validadores de lots.json", result)


NEW_MODULE = r'''
import json, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1])
sys.path[:0] = [str(root), str(root / "pilot/orchestrator")]
from pilot.orchestrator import reuse_assessment as ra, plan_lots, generate_chain
package = json.loads((root / "pilot/runs/req-619/analysis.json").read_text("utf-8"))
req = next(r for r in package["requirements"] if "-DATA-" in r["requirement_id"]
           and not r["requirement_id"].endswith("-BACKEND"))
# A synthetic DATA rule of a module without migrations (derived ids, no fixture code).
new = dict(req, requirement_id=req["requirement_id"] + "-OTRO-MODULO",
           source_requirement_id=req["source_requirement_id"] + "-OTRO-MODULO",
           scope_id=req["scope_id"].split("-")[0] + "-AUDIT-TRAIL-DATA")
registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))
schema = {"version": ra.SCHEMA_INDEX_VERSION, "base_commit": sys.argv[2]}
row = ra.assess(ra.index(root), [new], registry=registry, root=root, schema_index=schema)["obligations"][0]
m = "apps/time-service/src/main/resources/db/migration/V2__sbx_audit_trail.sql"
u = "apps/time-service/src/main/resources/db/rollback/U2__sbx_audit_trail.sql"
with tempfile.TemporaryDirectory() as folder:
    (Path(folder) / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [row], "schema_index": schema}))
    lot = plan_lots._data_visible_lots(Path(folder), [{"id": "S-N", "area": "DATA", "write_paths": [m, u]}],
                                       root)[0]
commands = generate_chain.acceptance("DATA", [m, u], data_chain=generate_chain.lot_data_chain(lot))
print(json.dumps({"decision": row["decision"], "evidence": row["evidence"].get("kind"),
                  "lot": lot, "acceptance_commands": commands}))
'''


def rehearsal_new_module(dest: Path):
    done = sh(sys.executable, "-c", NEW_MODULE, str(dest), HEAD, cwd=dest, env=clean_env(), check=False)
    result = (json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0
              else {"status": "ERROR", "stderr": done.stderr[-1500:]})
    (TEMP / "new_module.json").write_text(json.dumps(result), "utf-8")
    shown = {k: v for k, v in result.items() if k != "acceptance_commands"}
    shown["acceptance"] = [[c["name"], c["argv"]] for c in result.get("acceptance_commands", [])]
    log("NEW_MODULE", shown)
    section("1c. Módulo nuevo (en proceso, código del PR)", shown)


# ------------------------------------------------------------------ 2. old receipts

OLD_REPLAY = r'''
import hashlib, json, sys
from pathlib import Path
root = Path(sys.argv[1]); reqs = json.loads(sys.argv[2])
sys.path[:0] = [str(root), str(root / "pilot/orchestrator")]
from pilot.orchestrator import reuse_assessment as ra, generate_chain
from pilot.config.project_config import storage_path
canon = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))
index = ra.index(root)
out = {}
def attempt(fn):
    try:
        return canon(fn())
    except Exception as exc:
        return "ERROR:" + repr(exc)[:160]
for req in reqs:
    folder = storage_path("requests_root", root=root) / req
    row = {}
    stored = folder / "reuse_assessment.json"
    receipt = json.loads(stored.read_text("utf-8")) if stored.is_file() else None
    row["receipt_has_schema_index"] = isinstance(receipt, dict) and "schema_index" in receipt
    if hasattr(ra, "stored_schema_index"):
        row["stored_schema_index"] = list(ra.stored_schema_index(root, req))
    analysis = folder / "analysis.json"
    package = json.loads(analysis.read_text("utf-8")) if analysis.is_file() else None
    if package:
        kwargs = {}
        if isinstance(receipt, dict) and receipt.get("finding_policy") is not None:
            kwargs["finding_policy"] = receipt["finding_policy"]
        row["assess_index_only"] = attempt(lambda: ra.assess(index, package["requirements"], root=root, **kwargs))
        row["assess_current_registry"] = attempt(lambda: ra.assess(index, package["requirements"],
                                                                    registry=registry, root=root, **kwargs))
    lots_path = folder / "lots.json"
    templates = folder / "templates"
    if lots_path.is_file() and templates.is_dir():
        lots = json.loads(lots_path.read_text("utf-8"))["lots"]
        data = {}
        for path in sorted(templates.glob("*.task.json")):
            spec = json.loads(path.read_text("utf-8"))["task_spec"]
            lot = next((l for l in lots if l["area"] == "DATA"
                        and sorted(l["write_paths"]) == sorted(spec.get("write_path_patterns", []))), None)
            if lot is None:
                continue
            committed = [[c["name"], c["argv"], c.get("timeout_seconds")] for c in spec["acceptance_commands"]]
            fresh = [[c["name"], c["argv"], c.get("timeout_seconds")]
                     for c in generate_chain.acceptance("DATA", lot["write_paths"])]
            data[path.name] = {"equal_committed": fresh == committed,
                               "data_visible": lot.get("data_visible"), "sha256": canon(fresh)}
        row["data_templates"] = data
    out[req] = row
print(json.dumps(out, sort_keys=True))
'''


HISTORICAL = r'''
import hashlib, json, sys
from pathlib import Path
code, root, req = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path[:0] = [str(code), str(code / "pilot/orchestrator")]
from pilot.orchestrator import reuse_assessment as ra
canon = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
stored = json.loads(Path(sys.argv[4]).read_text("utf-8"))
package = json.loads(Path(sys.argv[5]).read_text("utf-8"))
registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8")) \
    if (root / "pilot/registry/implemented.json").is_file() else None
try:
    replay = ra.assess(ra.index(root), package["requirements"], registry=registry, root=root)
    print(json.dumps({"sha256": canon(replay), "equal_sealed_receipt": replay == stored,
                      "schema_index_key": "schema_index" in replay}))
except Exception as exc:
    print(json.dumps({"sha256": "ERROR:" + repr(exc)[:200]}))
'''

SEALED = {"req-391": "1ff474140bade1ea856db53292394a445864e12a",
          "req-619": "5700374f0b1aabf94bf962e0022644b00180903d"}


def historical_replay(codes: dict) -> dict:
    """req-391 and req-619 at their planning base (the sealing commit's first
    parent), with the sealed analysis: reuse assessment on main code and on
    this PR, against the sealed receipt."""
    out = {}
    for req, seal in SEALED.items():
        base = git("rev-parse", seal + "^1")
        tree = TEMP / ("hist-" + req)
        shutil.rmtree(tree, ignore_errors=True)
        tree.mkdir(parents=True)
        archive = subprocess.run(["git", "archive", base], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-xf", "-", "-C", str(tree)], input=archive, check=True)
        files = {}
        for name in ("reuse_assessment.json", "analysis.json"):
            files[name] = TEMP / f"{req}-{name}"
            files[name].write_bytes(subprocess.run(["git", "show", f"{seal}:{RUNS}/{req}/{name}"], cwd=ROOT,
                                                   capture_output=True, check=True).stdout)
        row = {"seal": seal, "base": base}
        for mode, code in codes.items():
            done = sh(sys.executable, "-c", HISTORICAL, str(code), str(tree), req,
                      str(files["reuse_assessment.json"]), str(files["analysis.json"]),
                      cwd=code, env=clean_env(), check=False, timeout=900)
            row[mode] = (json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip()
                         else {"sha256": "ERROR:" + done.stderr[-300:]})
        row["main_equals_pr"] = row["MAIN"].get("sha256") == row["PR"].get("sha256")
        out[req] = row
    return out


def rehearsal_old():
    """Old receipts (no schema_index), on main code and on this PR over the
    same tree: reuse assessment (index only, and with the current registry)
    and the DATA visibles of every published template against the template.
    A T7 rerun of an analysed request is not a replay (F4_A9_OUTPUT_DRIFT on
    main and on the PR alike)."""
    results, codes = {}, {}
    for mode, ref in (("MAIN", MAIN), ("PR", HEAD)):
        dest = clone("old-" + mode.lower(), ref)
        codes[mode] = dest
        done = sh(sys.executable, "-c", OLD_REPLAY, str(dest), json.dumps(OLD), cwd=dest, env=clean_env(),
                  check=False, timeout=1800)
        results[mode] = (json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0
                         else {"ERROR": done.stderr[-1500:]})
    lines = ["### 2. Recibos viejos (sin schema_index): código de main frente al del PR, mismo árbol", "",
             "| Pedido | Recibo con schema_index | stored_schema_index (PR) | assess solo índice igual |"
             " assess con registro actual igual | plantillas DATA: (= publicada, main = PR, data_visible) |",
             "|---|---|---|---|---|---|"]
    for req in OLD:
        m, p = results["MAIN"].get(req, {}), results["PR"].get(req, {})
        same_index = m.get("assess_index_only") == p.get("assess_index_only")
        same_registry = m.get("assess_current_registry") == p.get("assess_current_registry")
        templates = {t: (v["equal_committed"],
                         (m.get("data_templates") or {}).get(t, {}).get("sha256") == v["sha256"],
                         v["data_visible"]) for t, v in (p.get("data_templates") or {}).items()}
        log("OLD " + req, {"MAIN": m, "PR": p, "same_index_only": same_index,
                           "same_current_registry": same_registry, "data_templates": templates})
        lines.append(f"| {req} | {p.get('receipt_has_schema_index')} | {p.get('stored_schema_index')} | "
                     f"{same_index} | {same_registry} (`{str(p.get('assess_current_registry'))[:40]}`) | "
                     f"{templates or '—'} |")
    history = historical_replay(codes)
    for req, row in history.items():
        log("SEALED " + req, row)
    lines += ["", "Replay en la base de planificación (padre del commit sellado), análisis sellado:", "",
              "| Pedido | Sello | main = PR | main = recibo sellado | PR = recibo sellado | PR escribe schema_index |",
              "|---|---|---|---|---|---|"]
    lines += [f"| {req} | {r['seal'][:12]} | {r['main_equals_pr']} | {r['MAIN'].get('equal_sealed_receipt')} | "
              f"{r['PR'].get('equal_sealed_receipt')} | {r['PR'].get('schema_index_key')} |"
              for req, r in history.items()]
    if "ERROR" in results["MAIN"] or "ERROR" in results["PR"]:
        lines.append("\nERROR: `" + str(results.get("PR", {}).get("ERROR") or results["MAIN"].get("ERROR"))[-600:] + "`")
    SUMMARY.append("\n".join(lines) + "\n")


# ------------------------------------------------------------------ 5. visibles on PostgreSQL

V2_GOOD = ("-- Fictitious extension (rehearsal only).\n"
           "ALTER TABLE sbx_b2b_accounts ADD COLUMN locked_until timestamptz;\n"
           "CREATE INDEX sbx_b2b_accounts_locked_until_idx ON sbx_b2b_accounts (locked_until);\n")
U2_GOOD = ("DROP INDEX IF EXISTS sbx_b2b_accounts_locked_until_idx;\n"
           "ALTER TABLE sbx_b2b_accounts DROP COLUMN IF EXISTS locked_until;\n")
V2_RECREATE = ("CREATE TABLE IF NOT EXISTS sbx_b2b_accounts (id bigserial PRIMARY KEY, "
               "email varchar(254) NOT NULL);\n"
               "ALTER TABLE sbx_b2b_accounts ADD COLUMN locked_until timestamptz;\n")
U2_PARTIAL = "DROP INDEX IF EXISTS sbx_b2b_accounts_locked_until_idx;\n"
NEW_V = "CREATE TABLE sbx_audit_trail (id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, " \
        "event varchar(40) NOT NULL);\n"
NEW_U = "DROP TABLE IF EXISTS sbx_audit_trail;\n"


def pg_env(database="pilot"):
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "PGHOST": "127.0.0.1", "PGPORT": "5432",
            "PGDATABASE": database, "PGUSER": "pilot", "PGPASSWORD": "pilot", "LANG": "C.UTF-8"}


def psql(sql, database="pilot", check=True):
    return sh("psql", "-X", "-w", "-At", "-v", "ON_ERROR_STOP=1", "-c", sql, env=pg_env(database),
              check=check)


def run_visibles(dest: Path, commands: list[dict], *, reset=True, stop=True) -> list:
    from pilot.orchestrator import publish_exam as pe
    from pilot.worker_v08 import worker_db_env
    if reset:
        worker_db_env.reset_disposable_database()
    out = []
    for cmd in commands:
        argv = list(cmd["argv"])
        if argv[0] == "lf-python":
            argv[0] = LF_PYTHON
        done = subprocess.run(argv, cwd=dest, env=pe.visible_env(), capture_output=True, text=True,
                              timeout=int(cmd.get("timeout_seconds", 600)))
        reason = [l for l in (done.stdout + done.stderr).splitlines()
                  if "BLOCKED:" in l or "ERROR" in l or "LF_DATA_VISIBLE" in l][:2]
        out.append([cmd["name"], done.returncode, reason])
        if done.returncode != 0 and stop:
            break
    return out


def write_lot(dest: Path, v: str, u: str, vsql: str, usql: str):
    for path, text in ((v, vsql), (u, usql)):
        (dest / path).parent.mkdir(parents=True, exist_ok=True)
        (dest / path).write_text(text, "utf-8")


def rehearsal_visibles():
    state = json.loads(STATE.read_text("utf-8"))
    pr, main = Path(state["dests"]["PR"]), Path(state["dests"]["MAIN"])
    commands = state["registration"]["acceptance_commands"]
    lot = state["views"]["PR"]["lot"]
    v2 = next(p for p in lot["write_paths"] if "/migration/" in p)
    u2 = next(p for p in lot["write_paths"] if "/rollback/" in p)
    main_lot = state["views"]["MAIN"].get("lot")
    main_commands = ([{"name": n, "argv": a, "timeout_seconds": 180} for n, a in main_lot["acceptance"]]
                     if main_lot else None)
    named = {c["name"]: c for c in commands}
    psql_cmds = [named["data-migration-visible"], named["data-rollback-visible"]]
    rows = {}
    for label, (vsql, usql) in {"extiende (válida)": (V2_GOOD, U2_GOOD),
                                "recrea sbx_b2b_accounts": (V2_RECREATE, U2_GOOD),
                                "rollback parcial": (V2_GOOD, U2_PARTIAL)}.items():
        write_lot(pr, v2, u2, vsql, usql)
        if main_lot:
            mv = next(p for p in main_lot["write_paths"] if "/migration/" in p)
            mu = next(p for p in main_lot["write_paths"] if "/rollback/" in p)
            write_lot(main, mv, mu, vsql, usql)
        rows[label] = {"PR": run_visibles(pr, commands),
                       "MAIN": run_visibles(main, main_commands) if main_commands else None}
    # Each visible is self-contained: both orders on the same database, no reset in between.
    write_lot(pr, v2, u2, V2_GOOD, U2_GOOD)
    from pilot.worker_v08 import worker_db_env
    worker_db_env.reset_disposable_database()
    rows["orden migración->rollback->migración, sin reset"] = {
        "PR": run_visibles(pr, psql_cmds + psql_cmds[:1], reset=False, stop=False)}
    rows["orden rollback->migración->rollback, sin reset"] = {
        "PR": run_visibles(pr, psql_cmds[::-1] + psql_cmds[1:], reset=False, stop=False)}
    new = json.loads((TEMP / "new_module.json").read_text("utf-8"))
    if new.get("acceptance_commands"):
        nv = next(p for p in new["lot"]["write_paths"] if "/migration/" in p)
        nu = next(p for p in new["lot"]["write_paths"] if "/rollback/" in p)
        # The new module's V2 is checked beside V1 alone (the PR's V2 is removed).
        (pr / v2).unlink()
        (pr / u2).unlink()
        write_lot(pr, nv, nu, NEW_V, NEW_U)
        rows["módulo nuevo (V2 sbx_audit_trail)"] = {"PR": run_visibles(pr, new["acceptance_commands"])}
        (pr / nv).unlink()
        (pr / nu).unlink()
        write_lot(pr, v2, u2, V2_GOOD, U2_GOOD)
    for label, value in rows.items():
        log("VISIBLES " + label, value)
    lines = ["### 5. Visibles del lote DATA en el PostgreSQL desechable del examinador", "",
             "| Caso | PR (comando, código, motivo) | main (comando, código, motivo) |", "|---|---|---|"]
    fmt = lambda r: "<br>".join(f"{n}: {c} {m}" for n, c, m in r) if r else "—"
    lines += [f"| {k} | {fmt(v['PR'])} | {fmt(v.get('MAIN'))} |" for k, v in rows.items()]
    SUMMARY.append("\n".join(lines) + "\n")
    rehearsal_guard(pr, named["data-rollback-visible"])


def rehearsal_guard(pr: Path, command: dict):
    """Owner's condition 2 and addition 2: the guard on another database and
    over a Unix socket; the examiner connects over TCP to 127.0.0.1."""
    from pilot.orchestrator import publish_exam as pe
    result = {}
    env = pe.visible_env()
    result["visible_env_PG"] = {k: env.get(k) for k in ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER")}
    probe = subprocess.run(["psql", "-X", "-At", "-c", "SELECT current_database()||'|'||current_user||'|'||"
                            "coalesce(host(inet_server_addr()),'NULL')"], env=env, capture_output=True,
                           text=True)
    result["examiner_session (db|user|inet_server_addr)"] = probe.stdout.strip() or probe.stderr.strip()[-200:]
    psql("DROP DATABASE IF EXISTS otra WITH (FORCE)", "postgres")
    psql("CREATE DATABASE otra OWNER pilot TEMPLATE template0", "postgres")
    psql("CREATE TABLE sentinel (id integer); INSERT INTO sentinel VALUES (1)", "otra")
    argv = list(command["argv"])
    elsewhere = subprocess.run(argv, cwd=pr, env={**env, "PGDATABASE": "otra"}, capture_output=True, text=True)
    result["otra: returncode"] = elsewhere.returncode
    result["otra: guard message"] = "LF_DATA_VISIBLE_DATABASE_UNTRUSTED" in elsewhere.stderr
    result["otra: sentinel rows after"] = psql("SELECT count(*) FROM sentinel", "otra", check=False).stdout.strip()
    result["otra: public tables after"] = psql(
        "SELECT string_agg(table_name, ',') FROM information_schema.tables WHERE table_schema='public'",
        "otra", check=False).stdout.strip()
    psql("DROP DATABASE IF EXISTS otra WITH (FORCE)", "postgres")
    # Unix socket, as role pilot on the job database: inet_server_addr() is NULL.
    socket_cmd = ["sudo", "-n", "-u", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-1", "-d", "pilot",
                  "-c", "SET ROLE pilot", *argv[5:]]
    psql("CREATE TABLE IF NOT EXISTS socket_sentinel (id integer)", "pilot")
    over_socket = subprocess.run(socket_cmd, cwd=pr, capture_output=True, text=True)
    result["socket: returncode"] = over_socket.returncode
    result["socket: guard message"] = "LF_DATA_VISIBLE_DATABASE_UNTRUSTED" in over_socket.stderr
    result["socket: stderr tail"] = over_socket.stderr.strip()[-200:]
    result["socket: sentinel kept"] = psql(
        "SELECT count(*) FROM information_schema.tables WHERE table_name='socket_sentinel'",
        "pilot", check=False).stdout.strip()
    log("GUARD", result)
    section("5b. Guard: otra base y socket Unix (falla cerrado); conexión del examinador", result)


# ------------------------------------------------------------------ 6. canary

def rehearsal_canary():
    here = str(ROOT / "pilot/orchestrator")
    if here not in sys.path:
        sys.path.insert(0, here)  # generate_chain imports its siblings flat
    from pilot.orchestrator import exam_canary, generate_chain
    rows = []
    original = generate_chain.acceptance
    for label in ("generado hoy", "visibles V2 (data_chain=[])"):
        if label.startswith("visibles V2"):
            def chained(area, paths, **kw):
                if area == "DATA":
                    kw["data_chain"] = []
                return original(area, paths, **kw)
            generate_chain.acceptance = chained
        try:
            for attempt in range(1, 3):
                outcome = exam_canary.run("DATA", ROOT, LF_PYTHON)
                outcome.update(variant=label, run=attempt)
                print(json.dumps(outcome, sort_keys=True, ensure_ascii=False), flush=True)
                rows.append(outcome)
        finally:
            generate_chain.acceptance = original
    SUMMARY.append("### 6. Canario DATA (publish_exam.rehearse)\n\n"
                   + "\n".join("- `" + json.dumps(r, sort_keys=True, ensure_ascii=False) + "`"
                               for r in rows) + "\n")


# ------------------------------------------------------------------ 7. CHG-0788

def rehearsal_findings():
    # The examiner runtime (lf-python) has no pytest: the job's python3 runs the tests.
    done = sh(shutil.which("python3") or "python3", "-m", "pytest", "-q", "-p", "no:cacheprovider",
              "pilot/orchestrator/test_t7_open_findings.py",
              "pilot/orchestrator/test_t7_schema_index.py::test_chg0788_open_finding_still_annotates_a_data_row_of_an_existing_module",
              check=False, env=clean_env())
    tail = done.stdout.strip().splitlines()[-1:] if done.stdout else []
    result = {"returncode": done.returncode, "pytest": tail,
              "test_t7_open_findings.py unchanged vs main": sh(
                  "git", "diff", "--quiet", MAIN, HEAD, "--", "pilot/orchestrator/test_t7_open_findings.py",
                  check=False).returncode == 0}
    log("CHG0788", result)
    section("7. CHG-0788", result)


def finish():
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(SUMMARY))
    print("\n".join(SUMMARY))


def main() -> int:
    global MAIN, HEAD
    MAIN = git("rev-parse", "origin/main")
    HEAD = git("rev-parse", "HEAD")
    TEMP.mkdir(parents=True, exist_ok=True)
    phase = sys.argv[1] if len(sys.argv) > 1 else ""
    log("CONTEXT", {"main": MAIN, "head": HEAD, "phase": phase})
    steps = {"plan": (rehearsal_data, rehearsal_v3, rehearsal_old),
             "visibles": (rehearsal_visibles, rehearsal_canary, rehearsal_findings)}.get(phase)
    if steps is None:
        print("usage: chg0795_data_rehearsal.py plan|visibles")
        return 2
    for step in steps:
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            import traceback
            print("::warning::CHG0795_REHEARSAL_STEP_ERROR " + step.__name__ + " " + repr(exc)[:500])
            traceback.print_exc(limit=8)
    finish()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
