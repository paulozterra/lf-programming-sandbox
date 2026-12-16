"""Lecturas reproducibles en base_commit: reparto de reglas por lote y marcas de código del frontend.
Uso: python3 -I static_repro.py <args.json> <salida.json>  (desde la raíz del repo)"""
import json, re, subprocess, sys
a = json.load(open(sys.argv[1])); res = {"base_commit": a["base_commit"], "results": []}
def show(path): return subprocess.run(["git", "show", f"{a['base_commit']}:{path}"], capture_output=True, text=True, check=True).stdout
lots = json.loads(show(a["lots"]))["lots"]
by = {l["id"]: {"area": l["area"], "write_paths": l["write_paths"], "reqs": set(l["requirement_ids"])} for l in lots}
def owners(req): return [{"lot": k, "area": v["area"], "writes_frontend": any(p.startswith(a["frontend_prefix"]) for p in v["write_paths"])} for k, v in by.items() if req in v["reqs"]]
pos = {r: owners(r) for r in a["browser_rules"]}
res["results"].append({"case": "POSITIVE_browser_rules_only_in_backend_lot", "kind": "positive", "data": pos,
    "verdict": "DEFECT" if all(o and not any(x["writes_frontend"] for x in o) for o in pos.values()) else "NO_DEFECT"})
neg = {r: owners(r) for r in a["control_rules"]}
res["results"].append({"case": "NEGATIVE_browser_rules_in_frontend_lot", "kind": "negative", "data": neg,
    "verdict": "CONTROL_OK" if all(any(x["writes_frontend"] for x in o) for o in neg.values()) else "CONTROL_FAIL"})
marks = {}
for f in a["frontend_files"]:
    src = show(f)
    marks[f] = {"timeout_markers": {m: src.count(m) for m in a["timeout_markers"]}, "blur_markers": [ln.strip() for ln in src.splitlines() if any(m in ln for m in a["blur_validation_markers"])]}
res["results"].append({"case": "frontend_markers", "kind": "observed", "data": marks, "verdict": "OBSERVED"})
json.dump(res, open(sys.argv[2], "w"), indent=2, ensure_ascii=False)
print([[r["case"], r["verdict"]] for r in res["results"]])
