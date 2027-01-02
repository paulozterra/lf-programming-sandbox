#!/usr/bin/env python3
"""req-1729 audit: lot allocation of screen rules and literal measures (reads git only).
Usage (repo root): python3 -I static_repro.py <args.json> <out.json>"""
import json, re, subprocess, sys
A = json.load(open(sys.argv[1])); C = A["base_commit"]; res = []
def show(p): return subprocess.run(["git", "show", f"{C}:{p}"], capture_output=True, text=True, check=True).stdout
lots = json.loads(show(A["lots"]))["lots"]
def areas(rule):
    return sorted({l["area"] for l in lots if l["area"] != "CONTRATO" and any(r in ("REQ-" + rule, "REQ-" + rule + "-FRONTEND", "REQ-" + rule + "-BACKEND") for r in l["requirement_ids"] + l.get("reexamined_requirement_ids", []))})
def full_rule(area, rule):
    found = []
    def walk(o):
        if isinstance(o, dict):
            if o.get("rule_code") == rule or o.get("code") == rule or o.get("requirement_id") == "REQ-" + rule: found.append(1)
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    for p in A["worker_rules"][area]: walk(json.loads(show(p)))
    return bool(found)
obligations = json.loads(show(A["reuse"]))["obligations"]
def reuse(rule): return [{"requirement": o["requirement_id"], "decision": o["decision"], "file": o.get("path")} for o in obligations if o["requirement_id"].startswith("REQ-" + rule)]
for kind in ("screen_rules", "control_rules"):
    rows = {r: {"areas_with_exam": areas(r), "rule_given_to_frontend_worker": full_rule("FRONTEND", r), "reuse_decision": reuse(r)} for r in A[kind]}
    res.append({"name": kind, "as_expected": all("FRONTEND" in v["areas_with_exam"] for v in rows.values()), "observed": rows})
pat = re.compile(A["literal_pattern"])
css = show(A["page"]).split("const STYLES = `", 1)
css_first = css[0].count("\n") + 1
css_text = css[1].split("\n`;", 1)[0]
def strict(pattern):
    """Remaining literals inside the page's CSS only; interpolated tokens are masked, 1px hairlines are left out."""
    rx, hair, out = re.compile(pattern), re.compile(A["hairline_pattern"]), []
    for n, line in enumerate(css_text.splitlines(), css_first):
        for decl in re.split(r"[;{}]", re.sub(r"\$\{[^}]*\}", "TOKEN", line)):
            decl = decl.strip()
            m = rx.search(decl)
            if m and not hair.match(decl) and not re.match(r"(border(-\w+)?): 1px solid (TOKEN|var\()", decl): out.append([n, decl])
    return out
def scan(p):
    out = []
    for n, line in enumerate(show(p).splitlines(), 1):
        for m in pat.finditer(re.sub(r"\$\{[^}]*\}", "§", line)): out.append([n, m.group(0)])
    return out
for name, p in (("literal_measures_page", A["page"]), ("literal_measures_control_lib", A["control_page"])):
    r = scan(p); res.append({"name": name, "as_expected": not r, "observed": {"count": len(r), "lines": len({x[0] for x in r}), "literals": r}})
for name, key in (("remaining_colour_literals_css", "color_pattern"), ("remaining_measure_literals_css", "any_measure_pattern")):
    r = strict(A[key]); res.append({"name": name, "as_expected": not r, "observed": {"count": len(r), "lines": len({x[0] for x in r}), "literals": r}})
json.dump({"base_commit": C, "results": res}, open(sys.argv[2], "w"), ensure_ascii=False, indent=2)
for i, r in enumerate(res): print(i, r["as_expected"], r["name"], str(r["observed"])[:500])
