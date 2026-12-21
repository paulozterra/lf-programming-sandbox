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
c = a["coverage"]; tests = json.loads(show(c["tests"]))["cases"]
import hashlib
old = subprocess.run(["git", "show", f"{c['previous_commit']}:{c['page']}"], capture_output=True, text=True, check=True).stdout
changed = hashlib.sha256(old.encode()).hexdigest() != hashlib.sha256(show(c["page"]).encode()).hexdigest()
def cover(r): return {"page_rewritten": changed, "exam_lots": [k for k, v in by.items() if r in v["reqs"]], "characterization_cases": [{"selector": t.get("selector"), "viewport": t.get("viewport"), "css": t.get("css")} for t in tests if t.get("derived_from", "").startswith(r + ":")]}
for name, kind, rules in (("POSITIVE_layout_rules_without_exam_lot", "positive", c["layout_rules"]), ("NEGATIVE_changed_rules_with_exam_lot", "negative", c["control_rules"])):
    data = {r: cover(r) for r in rules}; bad = changed and all(not d["exam_lots"] for d in data.values())
    res["results"].append({"case": name, "kind": kind, "data": data, "verdict": ("DEFECT" if bad else "NO_DEFECT") if kind == "positive" else ("CONTROL_FAIL" if bad else "CONTROL_OK")})
json.dump(res, open(sys.argv[2], "w"), indent=2, ensure_ascii=False)
print([[r["case"], r["verdict"]] for r in res["results"]])
