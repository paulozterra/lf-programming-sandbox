"""Medidas y tipografía escritas a mano en el CSS de la pantalla (fuera de los tokens interpolados con ${...}).
Uso: python3 -I tokens_repro.py <args.json> <salida.json> (desde la raíz del repo; solo lee git)."""
import json, re, subprocess, sys
a = json.load(open(sys.argv[1])); res = {"base_commit": a["base_commit"], "results": []}
pat = re.compile(a["pattern"])
def scan(commit):
    src = subprocess.run(["git", "show", f"{commit}:{a['page']}"], capture_output=True, text=True, check=True).stdout
    rows = []
    for n, line in enumerate(src.splitlines(), 1):
        clean = re.sub(r"\$\{[^}]*\}", "§", line)
        for m in pat.finditer(clean): rows.append({"line": n, "declaration": m.group(0)})
    return rows
for name, kind, commit in (("POSITIVE_base_commit", "positive", a["base_commit"]), ("NEGATIVE_previous_commit", "negative", a["previous_commit"])):
    r = scan(commit); res["results"].append({"case": name, "kind": kind, "data": {"commit": commit, "count": len(r), "literals": r}, "verdict": ("DEFECT" if r else "NO_DEFECT") if kind == "positive" else ("CONTROL_OK" if not r else "CONTROL_FAIL")})
    print(name, len(r), [x["declaration"] for x in r])
json.dump(res, open(sys.argv[2], "w"), indent=2, ensure_ascii=False)
