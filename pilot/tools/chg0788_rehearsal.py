#!/usr/bin/env python3
"""TEMPORARY (CHG-0788 rehearsal; removed before merge). Log and step summary only.

Runs T7 in throwaway local clones under $RUNNER_TEMP, with a disposable PG17
selector. Never pushes, opens PRs or issues, uploads artifacts, or calls the
GitHub API (GH_TOKEN/GITHUB_TOKEN are removed from every T7 run).

1. A in shadow on real requests (req-1005, req-286) at their base: original
   code vs base + this PR's diff; the four planning files are compared byte
   for byte with main, and the shadow report is printed.
2. B on a simulated V3 (request text of req-1005) on main code vs this PR.
3. Old requests: T7 replay at their base (original vs + PR diff) and on the
   current main (main vs this PR); outcomes must match.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
sys.path.insert(0, str(ROOT))
from pilot.config.project_config import repo_storage  # noqa: E402
RUNS = repo_storage()["requests_root"].rstrip("/")
TEMP = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "chg0788"
FILES = ("reuse_assessment.json", "atomized_inputs.json", "lots.json", "chain_plan.json", "state.json")
OLD = ["req-175", "req-180", "req-186", "req-275", "req-286", "req-391", "req-619",
       "req-652", "req-825", "req-973", "req-1005"]
V3 = "req-990001"
SUMMARY = []


def sh(*argv, cwd=ROOT, check=True, env=None, timeout=900):
    done = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=True, env=env,
                          timeout=timeout)
    if check and done.returncode != 0:
        raise RuntimeError(" ".join(argv) + "\n" + done.stderr[-2000:])
    return done


def git(*argv, cwd=ROOT, check=True):
    return sh("git", *argv, cwd=cwd, check=check).stdout.strip()


MAIN = HEAD = PATCH = ""
CODE: list = []


def init():
    """Resolved at run time only (the workflow command smoke check imports)."""
    global MAIN, HEAD, CODE, PATCH
    MAIN = git("rev-parse", "origin/main")
    HEAD = git("rev-parse", "HEAD")
    CODE = [p for p in git("diff", "--name-only", MAIN, HEAD).splitlines()
            if (p.startswith(("analysis/", "pilot/")) and not p.startswith("pilot/tools/chg0788")
                and "/test_" not in p)]
    PATCH = sh("git", "diff", "--binary", MAIN, HEAD, "--", *CODE).stdout


def clone(name: str, ref: str, main_ref: str) -> Path:
    dest = TEMP / name
    sh("rm", "-rf", str(dest))
    sh("git", "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(dest))
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach", ref, cwd=dest)
    git("remote", "set-url", "origin", "https://github.com/paulozterra/lf-programming-sandbox.git", cwd=dest)
    git("update-ref", "refs/remotes/origin/main", main_ref, cwd=dest)
    git("update-ref", "refs/heads/main", main_ref, cwd=dest)
    return dest


def _clean_apply(dest: Path, text: str, *flags) -> bool:
    patch = TEMP / "pr.patch"
    patch.write_text(text, encoding="utf-8")
    done = sh("git", "apply", *flags, str(patch), cwd=dest, check=False)
    conflicts = git("ls-files", "-u", cwd=dest)
    compiled = all(sh(sys.executable, "-m", "py_compile", str(dest / f), check=False).returncode == 0
                   for f in CODE if f.endswith(".py") and (dest / f).exists())
    if done.returncode == 0 and not conflicts and compiled:
        return True
    git("checkout", "-q", "--force", "HEAD", "--", ".", cwd=dest)
    git("reset", "-q", cwd=dest)
    return False


def overlay(dest: Path) -> str:
    """This PR's diff on the request's base; never a partial or conflicted file."""
    if _clean_apply(dest, PATCH):
        return "PR_DIFF"
    if _clean_apply(dest, PATCH, "--3way"):
        return "PR_DIFF_3WAY"
    reduced = sh("git", "diff", "--binary", MAIN, HEAD, "--", "pilot/orchestrator/reuse_assessment.py",
                 "analysis/a9/front_bindings.py", "analysis/a9/package.py").stdout
    if _clean_apply(dest, reduced, "--3way"):
        return "REUSE_AND_A9_ONLY"
    return "PATCH_NOT_APPLICABLE"


def generated_commit(req: str) -> str:
    """Commit where T7's generated files for req first entered main."""
    return git("log", "--format=%H", "--diff-filter=A", MAIN, "--",
               f"{RUNS}/{req}/reuse_assessment.json").splitlines()[-1]


def main_artifacts(dest: Path, req: str):
    """The request folder exactly as T7 generated it (not later stages)."""
    source = generated_commit(req)
    folder = dest / RUNS / req
    sh("rm", "-rf", str(folder))
    folder.mkdir(parents=True)
    for name in git("ls-tree", "-r", "--name-only", source, "--", f"{RUNS}/{req}/").splitlines():
        if name.endswith("/state.json"):
            continue  # T7 regenerates it from INTAKE_ACCEPTED; compared below
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.run(["git", "show", f"{source}:{name}"], cwd=ROOT,
                                          capture_output=True, check=True).stdout)


def t7(dest: Path, req: str, base: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN",
                                                              "GITHUB_STEP_SUMMARY")}
    try:
        done = sh(sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                  "--root", ".", "--request-id", req, "--base-head-sha", base,
                  cwd=dest, check=False, env=env, timeout=900)
    except subprocess.TimeoutExpired:
        return {"outcome": "TIMEOUT", "stderr": ""}
    blocked = [l for l in done.stderr.splitlines() if l.startswith("T7_BLOCKED:")]
    if done.returncode == 0:
        outcome = json.loads(done.stdout.strip().splitlines()[-1]).get("status")
    elif blocked:
        outcome = blocked[-1]
    else:
        outcome = "ERROR:" + (done.stderr.strip().splitlines() or ["?"])[-1][:160]
    if done.returncode != 0:
        tail = [l for l in done.stderr.splitlines()
                if not l.startswith(("T7_FINDING_POLICY:", "RULE_COVERAGE_SHADOW:"))][-12:]
        log("T7_STDERR_TAIL " + req + " " + str(dest.name), tail)
    return {"outcome": outcome, "stderr": done.stderr}


def chain_diagnostic(dest: Path, req: str):
    """When lots exist but no chain plan: rerun generate_chain with traceback."""
    folder = dest / RUNS / req
    if not (folder / "lots.json").exists() or (folder / "chain_plan.json").exists():
        return
    probe = ("import json,sys,traceback\n"
             "from pathlib import Path\n"
             "sys.path[:0]=['.','pilot/orchestrator']\n"
             "from pilot.orchestrator import generate_chain\n"
             "lots=json.loads(Path(sys.argv[1]).read_text())\n"
             "try:\n"
             "    generate_chain.generate(Path('.'),sys.argv[2],lots)\n"
             "    print('CHAIN_OK')\n"
             "except Exception:\n"
             "    traceback.print_exc(limit=6)\n")
    done = sh(sys.executable, "-c", probe, str(folder / "lots.json"), req, cwd=dest, check=False)
    log("CHAIN_DIAGNOSTIC " + req + " " + dest.name,
        (done.stdout + done.stderr).strip().splitlines()[-14:])
    lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    reuse = json.loads((folder / "reuse_assessment.json").read_text("utf-8"))["obligations"]
    for lot in lots:
        paths = set(lot.get("write_paths", []))
        contexts = [[r["requirement_id"], r["decision"], c.get("path"), (c.get("sha256") or "")[:10]]
                    for r in reuse for c in r.get("reuse_context", []) if c.get("path") in paths]
        extends = [[r["requirement_id"], r.get("path"), (r.get("sha256") or "")[:10], r.get("write_paths")]
                   for r in reuse if r["decision"] == "EXTEND"
                   and r["requirement_id"] in lot.get("requirement_ids", [])]
        log("CHAIN_CONTEXT " + lot["id"], {"contexts_in_paths": contexts, "extends": extends})


def same_as_main(dest: Path, req: str) -> dict:
    out = {}
    for name in FILES:
        path = dest / RUNS / req / name
        ref = subprocess.run(["git", "show", f"{generated_commit(req)}:{RUNS}/{req}/{name}"],
                             cwd=ROOT, capture_output=True)
        if ref.returncode != 0:
            out[name] = "ABSENT_ON_MAIN" if not path.exists() else "NEW_FILE"
        elif not path.exists():
            out[name] = "MISSING"
        else:
            out[name] = "IDENTICAL" if (hashlib.sha256(path.read_bytes()).hexdigest()
                                        == hashlib.sha256(ref.stdout).hexdigest()) else "DIFFERENT"
    return out


def base_of(req: str) -> str:
    raw = subprocess.run(["git", "show", f"{MAIN}:{RUNS}/{req}/atomized_inputs.json"],
                         cwd=ROOT, capture_output=True)
    if raw.returncode == 0:
        return json.loads(raw.stdout)["target_binding"]["base_head_sha"]
    # REUSE_AS_IS-only requests: the commit that submitted request.md on main.
    return git("log", "--format=%H", "--diff-filter=A", MAIN, "--", f"{RUNS}/{req}/request.md").splitlines()[-1]


def lots_without_pg06(dest: Path, req: str):
    path = dest / RUNS / req / "lots.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text("utf-8"))
    data.pop("pg06_source_inputs", None)
    return data


def log(title: str, value):
    print("CHG0788_REHEARSAL " + title + " " + json.dumps(value, sort_keys=True, ensure_ascii=False))


def replay_at_base(req: str) -> dict:
    base = base_of(req)
    result = {"base": base}
    for mode in ("ORIGINAL", "PR"):
        dest = clone(f"{req}-{mode.lower()}", base, base)
        if mode == "PR":
            result["overlay"] = overlay(dest)
            if result["overlay"] == "PATCH_NOT_APPLICABLE":
                result["PR"] = {"outcome": "SKIPPED:PATCH_NOT_APPLICABLE", "files": {}}
                result["PR_lots"] = None
                result["PR_dest"] = str(dest)
                continue
        main_artifacts(dest, req)
        run = t7(dest, req, base)
        result[mode] = {"outcome": run["outcome"], "files": same_as_main(dest, req),
                        "legacy_notice": "T7_FINDING_POLICY:LEGACY_RECEIPT_WITHOUT_POLICY" in run["stderr"]}
        result[mode + "_lots"] = lots_without_pg06(dest, req)
        result[mode + "_dest"] = str(dest)
    original_lots, pr_lots = result.pop("ORIGINAL_lots"), result.pop("PR_lots")
    result["lots_equal_without_pg06_block"] = (None if result.get("overlay") == "PATCH_NOT_APPLICABLE"
                                               else original_lots == pr_lots)
    return result


def rehearsal_1_and_3():
    rows = {}
    for req in OLD:
        row = replay_at_base(req)
        dest = Path(row.pop("PR_dest"))
        row.pop("ORIGINAL_dest")
        log("BASE_REPLAY " + req, row)
        rows[req] = row
    # Shadow report (A) on the real committed artifacts, with this PR's code.
    shadow = clone("shadow-pr", HEAD, HEAD)
    for req in ("req-1005", "req-286"):
        report = sh(sys.executable, "pilot/orchestrator/rule_coverage.py", "--root", ".",
                    "--request-id", req, cwd=shadow, check=False)
        if report.returncode == 0:
            data = json.loads(report.stdout)
            rows[req]["shadow_summary"] = data["summary"]
            rows[req]["shadow_without_lot"] = data["without_lot"]
            log("SHADOW " + req, {"summary": data["summary"], "without_lot": data["without_lot"],
                                  "cutoff": data["cutoff_commit"]})
            sys.path.insert(0, str(ROOT))
            from pilot.orchestrator.rule_coverage import render
            SUMMARY.append(render(data))
        else:
            log("SHADOW_ERROR " + req, report.stderr[-400:])
    current = {}
    for mode, ref in (("MAIN", MAIN), ("PR", HEAD)):
        dest = clone("current-" + mode.lower(), ref, ref)
        for req in OLD:
            run = t7(dest, req, ref)
            current.setdefault(req, {})[mode] = run["outcome"]
    for req in OLD:
        current[req]["same"] = current[req]["MAIN"] == current[req]["PR"]
        log("CURRENT_MAIN_REPLAY " + req, current[req])
    lines = ["### Ensayo 1 y 3 — pedidos reales y viejos", "",
             "| Pedido | Base | Overlay | T7 original | T7 + PR | 4 archivos (+PR) | Lotes iguales sin bloque PG-06 | main actual | PR | Igual |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for req in OLD:
        r, c = rows[req], current[req]
        files = ",".join(f"{k.split('.')[0]}={v}" for k, v in r["PR"]["files"].items())
        lines.append(f"| {req} | {r['base'][:10]} | {r.get('overlay')} | {r['ORIGINAL']['outcome']} | "
                     f"{r['PR']['outcome']} | {files} | {r['lots_equal_without_pg06_block']} | "
                     f"{c['MAIN']} | {c['PR']} | {c['same']} |")
    SUMMARY.append("\n".join(lines) + "\n")


def _rule(rid: str) -> str:
    import re
    code = rid[4:] if rid.startswith("REQ-") else rid
    return re.sub(r"-(BACKEND|FRONTEND|DATA|CONTRATO|INFRA)\Z", "", code)


def rehearsal_2():
    views = {}
    for mode, ref in (("MAIN", MAIN), ("PR", HEAD)):
        dest = clone("v3-" + mode.lower(), ref, ref)
        folder = dest / RUNS / V3
        folder.mkdir(parents=True)
        # Same request text as the last real login request (req-1005).
        (folder / "request.md").write_bytes(subprocess.run(
            ["git", "show", f"{MAIN}:{RUNS}/req-1005/request.md"], cwd=ROOT,
            capture_output=True, check=True).stdout)
        (folder / "request_meta.json").write_bytes(subprocess.run(
            ["git", "show", f"{MAIN}:{RUNS}/req-1005/request_meta.json"], cwd=ROOT,
            capture_output=True, check=True).stdout)
        run = t7(dest, V3, ref)
        chain_diagnostic(dest, V3)
        view = {"outcome": run["outcome"],
                "policy_notes": [l for l in run["stderr"].splitlines() if l.startswith("T7_FINDING_POLICY:")]}
        load = lambda n: json.loads((folder / n).read_text("utf-8")) if (folder / n).exists() else None
        analysis, reuse, plan, chain = (load(n) for n in ("analysis.json", "reuse_assessment.json",
                                                           "lots.json", "chain_plan.json"))
        if analysis:
            view["requirements"] = len(analysis["requirements"])
            view["derived"] = sorted(r["requirement_id"] for r in analysis["requirements"]
                                     if r.get("derived_from_requirement_id"))
            view["data_rules"] = {r["source_requirement_id"] for r in analysis["requirements"]
                                  if str(r.get("scope_id", "")).endswith("-DATA")}
        if reuse:
            view["decisions"] = {r["requirement_id"]: r["decision"] for r in reuse["obligations"]}
            view["reuse_rows"] = {r["requirement_id"]: r for r in reuse["obligations"]}
            view["policy"] = reuse.get("finding_policy")
        if plan:
            view["lots"] = [{"id": l["id"], "area": l.get("area"), "lot_kind": l.get("lot_kind"),
                             "write_paths": l.get("write_paths", []),
                             "requirement_ids": l.get("requirement_ids", [])} for l in plan["lots"]]
        if chain:
            view["chain_tasks"] = len(chain.get("bindings", []))
        if plan:
            # What the Worker receives: requirement ids resolved by the real
            # business_context against this run's analysis.json (ids only).
            probe = (
                "import json,sys\n"
                "from pathlib import Path\n"
                "from pilot.worker_v08.business_context import material\n"
                "plan=json.loads(Path(sys.argv[1]).read_text())\n"
                "out={}\n"
                "for l in plan['lots']:\n"
                "    if l.get('area') in ('BACKEND','FRONTEND','DATA') and not l.get('lot_kind') and l.get('requirement_ids'):\n"
                "        try:\n"
                "            doc=json.loads(material(Path('.'),sys.argv[2],l['requirement_ids'],l['area'])['reglas_negocio.json'])\n"
                "            out[l['id']]=[r['requirement_id'] for r in doc['requirements']]\n"
                "        except Exception as exc:\n"
                "            out[l['id']]='ERROR:'+str(exc)[:200]\n"
                "print(json.dumps(out))\n")
            ctx = sh(sys.executable, "-c", probe, str(folder / "lots.json"), V3, cwd=dest, check=False)
            view["worker_context"] = (json.loads(ctx.stdout) if ctx.returncode == 0
                                      else "ERROR:" + ctx.stderr[-300:])
        if mode == "PR" and plan:
            report = sh(sys.executable, "pilot/orchestrator/rule_coverage.py", "--root", ".",
                        "--request-id", V3, cwd=dest, check=False)
            if report.returncode == 0:
                data = json.loads(report.stdout)
                view["shadow_summary"] = data["summary"]
                SUMMARY.append(render_v3_coverage(data))
        views[mode] = view
    main, pr = views["MAIN"], views["PR"]
    log("V3_OUTCOME", {"MAIN": main["outcome"], "PR": pr["outcome"]})
    log("V3_DERIVED", {"MAIN": main.get("derived"), "PR": pr.get("derived")})
    changed = {rid: [main.get("decisions", {}).get(rid), d]
               for rid, d in pr.get("decisions", {}).items() if main.get("decisions", {}).get(rid) != d}
    log("V3_CHANGED_DECISIONS", changed)
    log("V3_LOTS", {"MAIN": main.get("lots"), "PR": pr.get("lots")})
    log("V3_CHAIN_TASKS", {"MAIN": main.get("chain_tasks"), "PR": pr.get("chain_tasks")})
    log("V3_WORKER_CONTEXT_IDS", {"MAIN": main.get("worker_context"), "PR": pr.get("worker_context")})
    log("V3_POLICY_NOTES", pr.get("policy_notes"))
    data_rows = {rid: {k: r.get(k) for k in ("decision", "reason", "write_paths", "path")}
                 | {"open_findings": r.get("evidence", {}).get("open_findings")}
                 for rid, r in pr.get("reuse_rows", {}).items() if _rule(rid) in pr.get("data_rules", set())}
    log("V3_DATA", {"rows": data_rows,
                    "data_lots": [l for l in pr.get("lots") or [] if l["area"] == "DATA"]})
    placement = []
    for d in (pr.get("policy") or {}).get("open_defects", []):
        holders = [(l["id"], rid) for l in pr.get("lots") or []
                   for rid in l["requirement_ids"]
                   if l["area"] == d["area"] and not l.get("lot_kind")
                   and d["file"] in l["write_paths"] and _rule(rid) == d["rule_code"]]
        placement.append({**d, "lots": holders})
    log("V3_FINDING_PLACEMENT", placement)
    scope = lambda v: {l["id"] + ":" + str(l["area"]): sorted({_rule(r) for r in l["requirement_ids"]})
                       for l in v.get("lots") or [] if l["area"] not in ("CONTRATO", "INFRA") and not l.get("lot_kind")}
    log("V3_EXAM_SCOPE_RULES", {"MAIN": scope(main), "PR": scope(pr)})
    lines = ["### Ensayo 2 — V3 simulado (mismo texto de pedido que req-1005)", "",
             f"T7 main: `{main['outcome']}` · T7 PR: `{pr['outcome']}`", "",
             "Obligaciones derivadas nuevas: " + ", ".join(sorted(set(pr.get("derived") or [])
                                                                  - set(main.get("derived") or []))), "",
             "| Requisito | main | PR |", "|---|---|---|"]
    lines += [f"| {rid} | {a} | {b} |" for rid, (a, b) in sorted(changed.items())]
    lines += ["", "| Lote (PR) | Área | write_paths | requirement_ids |", "|---|---|---|---|"]
    lines += [f"| {l['id']} {l.get('lot_kind') or ''} | {l['area']} | {'<br>'.join(l['write_paths'])} | "
              f"{'<br>'.join(l['requirement_ids'])} |" for l in pr.get("lots") or []]
    lines += ["", "| Lote (main) | Área | write_paths | requirement_ids |", "|---|---|---|---|"]
    lines += [f"| {l['id']} {l.get('lot_kind') or ''} | {l['area']} | {'<br>'.join(l['write_paths'])} | "
              f"{'<br>'.join(l['requirement_ids'])} |" for l in main.get("lots") or []]
    lines += ["", "| Hallazgo DEFECT abierto | Regla | location.file | Requisito en lote | Lote |",
              "|---|---|---|---|---|"]
    lines += [f"| {p['finding']} | {p['rule_code']} | {p['file']} | "
              f"{', '.join(r for _, r in p['lots']) or 'NINGUNO'} | {', '.join(sorted({i for i, _ in p['lots']})) or 'NINGUNO'} |"
              for p in placement]
    lines += ["", "DATA: " + json.dumps(data_rows, ensure_ascii=False)]
    SUMMARY.append("\n".join(lines) + "\n")


def render_v3_coverage(data):
    sys.path.insert(0, str(ROOT))
    from pilot.orchestrator.rule_coverage import render
    return render(data)


def main() -> int:
    init()
    TEMP.mkdir(parents=True, exist_ok=True)
    log("CONTEXT", {"main": MAIN, "head": HEAD, "pr_code_files": CODE})
    for step in (rehearsal_2, rehearsal_1_and_3):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            print("::warning::CHG0788_REHEARSAL_STEP_ERROR " + step.__name__ + " " + repr(exc)[:500])
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(SUMMARY))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
