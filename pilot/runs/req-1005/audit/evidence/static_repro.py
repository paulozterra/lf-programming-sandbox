"""Static reproducer (read-only, git show at base_commit). Usage: python3 static_repro.py <args.json>"""
import json, re, subprocess, sys

a = json.load(open(sys.argv[1]))
B = a["base_commit"]
git = lambda *x: subprocess.run(["git", *x], capture_output=True, text=True).stdout
show = lambda p: git("show", f"{B}:{p}")
out = []
# 1) traza de error del lado servidor
for term, case in ((a["trace_term"], "TRACE_positive"), (a["trace_control_term"], "TRACE_negative_control")):
    hits = [l for l in git("grep", "-n", "-i", term, B, "--", a["backend_dir"]).splitlines() if l]
    out.append({"case": case, "term": term, "hits": len(hits)})
# 2) reparto de reglas por lote
rules = sorted(c.split(" ::")[0].removeprefix("RULE:") for c in json.load(open(a["audit_input"]))["acceptance_criteria"])
lots = json.loads(show(a["lots"]))["lots"]
assigned = {r.removeprefix("REQ-").removesuffix("-BACKEND").removesuffix("-FRONTEND")
            for l in lots for r in l.get("requirement_ids", [])}
out.append({"case": "LOTS_positive_rules_without_lot", "total_rules": len(rules),
            "without_lot": [r for r in rules if r not in assigned]})
out.append({"case": "LOTS_negative_control_rules_with_lot", "with_lot": [r for r in rules if r in assigned],
            "lots": {(l.get("lot_id") or l.get("id")): l.get("area") for l in lots}})
# 3) valores directos
hexre = re.compile(r"#[0-9A-Fa-f]{6}\b")
for p, case in ((a["lib"], "HEX_positive_lib"), (a["page"], "HEX_negative_control_page")):
    src = show(p)
    out.append({"case": case, "file": p, "hex_literals": len(hexre.findall(src)),
                "px_literals": len(re.findall(r"\b\d+px\b", src))})
print(json.dumps(out, ensure_ascii=False, indent=1))
