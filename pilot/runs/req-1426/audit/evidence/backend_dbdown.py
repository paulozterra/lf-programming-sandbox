"""Falla de la base: con Postgres local arriba (control) y detenido (positivo), qué estado devuelve el login.
Uso: python3 -I backend_dbdown.py <args.json> <salida.json> <fase: db_up|db_down>
Solo contra el time-service y el Postgres locales del auditor."""
import json, sys, time, urllib.request, urllib.error
args = json.load(open(sys.argv[1])); out = sys.argv[2]; phase = sys.argv[3]
def call(method, path, body=None, headers=None):
    req = urllib.request.Request(args["base_url"] + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    t0 = time.perf_counter()
    try:
        r = urllib.request.urlopen(req, timeout=90); st, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        st, raw = e.code, e.read()
    try: body = json.loads(raw) if raw else None
    except Exception: body = {"_raw": raw.decode(errors="replace")[:200]}
    return {"status": st, "ms": round((time.perf_counter() - t0) * 1000), "body": body}
lg = call("POST", "/api/saly/auth/login", {"email": args["missing_email"], "password": args["wrong_password"]})
ss = call("GET", "/api/saly/auth/session", headers={"Authorization": "Bearer token-falso"})
try: prev = json.load(open(out))
except Exception: prev = {"base_commit": args["base_commit"], "results": []}
verdict = {"db_up": "CONTROL_OK" if lg["status"] == 401 else "CONTROL_FAIL",
           "db_down": "DEFECT" if lg["status"] != 503 else "NO_DEFECT"}[phase]
prev["results"].append({"case": ("NEGATIVE_" if phase == "db_up" else "POSITIVE_") + phase, "kind": "negative" if phase == "db_up" else "positive",
                        "data": {"login": lg, "login_has_token": "session_token" in (lg["body"] or {}), "session": ss}, "verdict": verdict})
json.dump(prev, open(out, "w"), indent=2, ensure_ascii=False); print(phase, lg["status"], verdict)
