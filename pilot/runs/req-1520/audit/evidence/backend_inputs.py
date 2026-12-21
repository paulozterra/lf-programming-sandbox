"""Peticiones fuera de esquema o con texto límite contra el login local: estado y código devueltos.
Uso: python3 -I backend_inputs.py <args.json> <salida.json>. Los cuerpos y cabeceras van en el JSON de argumentos.
body_json es el texto JSON tal cual; "@fill254@" se reemplaza por letras hasta 254 caracteres. Solo contra 127.0.0.1."""
import http.client, json, sys, urllib.parse
a = json.load(open(sys.argv[1])); u = urllib.parse.urlparse(a["base_url"]); assert u.hostname == "127.0.0.1"
res = {"base_commit": a["base_commit"], "results": []}
for c in a["cases"]:
    raw = c["body_json"]
    if "@fill254@" in raw:
        mail = json.loads(raw)["email"]; raw = raw.replace("@fill254@", "a" * (254 - len(mail) + len("@fill254@")))
    h = http.client.HTTPConnection(u.hostname, u.port, timeout=30); h.request("POST", a["path"], raw.encode(), c["headers"])
    r = h.getresponse(); t = r.read().decode(errors="replace")
    try: b = json.loads(t)
    except Exception: b = {"_raw": t[:120]}
    d = {"status": r.status, "outcome": b.get("outcome"), "error_code": b.get("error_code"), "keys": sorted(b)}
    ok = r.status == c["expect_status"]
    v = "OBSERVED" if c["kind"] == "observed" else ("CONTROL_OK" if ok else "CONTROL_FAIL") if c["kind"] == "negative" else ("NO_DEFECT" if ok else "DEFECT")
    res["results"].append({"case": c["name"], "kind": c["kind"], "data": {**d, "expected_status": c["expect_status"]}, "verdict": v}); print(c["name"], d, v)
json.dump(res, open(sys.argv[2], "w"), ensure_ascii=False, indent=2)
