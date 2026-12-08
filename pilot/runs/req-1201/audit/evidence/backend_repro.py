"""Reproductor BACKEND (auditoría): time-service del commit de cierre levantado en local.
Solo contra 127.0.0.1. Argumentos en backend_repro_args.json."""
import json, sys, time, statistics, urllib.request, urllib.error
import psycopg2, bcrypt

a = json.load(open(sys.argv[1]))
# Contraseña local de prueba: solo por variable de entorno, nunca en el repo.
PW = __import__("os").environ[a["password_env"]]
PW_HASH = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(10)).decode(); B = a["base_url"]; res = []
def req(method, path, token=None, body=None, headers=None):
    h = dict(headers or {})
    if token: h["Authorization"] = token
    data = None
    if body is not None: data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    r = urllib.request.Request(B + path, data=data, headers=h, method=method)
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(r) as resp: st, hd, raw = resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e: st, hd, raw = e.code, dict(e.headers), e.read()
    ms = (time.perf_counter() - t) * 1000
    try: js = json.loads(raw) if raw else None
    except ValueError: js = raw.decode(errors="replace")
    return {"status": st, "content_type": hd.get("Content-Type"), "body": js, "ms": round(ms, 2), "headers": hd}
def rec(case, r, ok, note=""):
    res.append({"case": case, "status": r["status"], "content_type": r["content_type"], "body": r["body"], "ms": r["ms"], "pass": bool(ok), "note": note})
def login(email):
    r = req("POST", "/api/auth/login", body={"email": email, "password": PW})
    return "Bearer " + r["body"]["token"]

db = psycopg2.connect(a["dsn"]); db.autocommit = True; c = db.cursor()
c.execute("INSERT INTO sbx_companies (code, legal_name) VALUES (%s,'Empresa Auditoria Vacia') ON CONFLICT DO NOTHING", [a["empty_company"]])
c.execute("INSERT INTO sbx_b2b_accounts (email,password_hash,company_code,profile,status) VALUES (%s,%s,%s,'SBX_B2B_OPERADOR','ACTIVE') ON CONFLICT DO NOTHING", [a["empty_email"], PW_HASH, a["empty_company"]])
c.execute("SELECT k.id FROM sbx_collaborators k JOIN sbx_companies c ON c.id=k.company_id WHERE c.code=%s ORDER BY k.id LIMIT 1", [a["company2"]]); foreign_id = c.fetchone()[0]
c.execute("SELECT document_number FROM sbx_collaborators k JOIN sbx_companies c ON c.id=k.company_id WHERE c.code=%s", [a["company2"]]); foreign_names = None
c.execute("SELECT full_name FROM sbx_collaborators k JOIN sbx_companies c ON c.id=k.company_id WHERE c.code=%s", [a["company2"]]); foreign_names = {x[0] for x in c.fetchall()}

tok = login(a["demo_email"])
r = req("GET", "/api/v1/collaborators", tok); names = [i["full_name"] for i in r["body"]["items"]]
amounts = [i["monthly_salary"] for i in r["body"]["items"]]
rec("LIST demo company1 order and fields", r, r["status"] == 200 and names == a["expected_order"] and not (set(names) & foreign_names)
    and all(isinstance(m["amount"], str) and m["amount"].split(".")[1].__len__() == 2 and m["currency"] == "PEN" for m in amounts)
    and all(set(i) == {"id", "document_number", "full_name", "status", "monthly_salary"} for i in r["body"]["items"]))
own_id = r["body"]["items"][0]["id"]
r2 = req("GET", "/api/v1/collaborators" + a["selector_query"], tok)
rec("ISOLATION selector params ignored", r2, r2["status"] == 200 and r2["body"] == r["body"])
r3 = req("GET", "/api/v1/collaborators" + a["sqli_query"], tok)
rec("SQLI query param ignored", r3, r3["status"] == 200 and r3["body"] == r["body"])
ro = req("GET", f"/api/v1/collaborators/{own_id}", tok)
rec("DETAIL own id 200", ro, ro["status"] == 200 and ro["body"] == r["body"]["items"][0])
rf = req("GET", f"/api/v1/collaborators/{foreign_id}", tok)
rn = req("GET", f"/api/v1/collaborators/{a['nonexistent_id']}", tok)
rec("DETAIL foreign id 404", rf, rf["status"] == 404)
rec("DETAIL nonexistent id 404 same body/type", rn, rn["status"] == 404 and rn["body"] == rf["body"] and rn["content_type"] == rf["content_type"])
rs = req("GET", f"/api/v1/collaborators/{a['sqli_id']}", tok)
rec("SQLI path id -> 404 without leak", rs, rs["status"] == 404 and rs["body"] == rn["body"])
tf, tn = [], []
for _ in range(a["timing_samples"]):
    tf.append(req("GET", f"/api/v1/collaborators/{foreign_id}", tok)["ms"]); tn.append(req("GET", f"/api/v1/collaborators/{a['nonexistent_id']}", tok)["ms"])
res.append({"case": "TIMING foreign vs nonexistent (median ms)", "foreign_median": round(statistics.median(tf), 2), "nonexistent_median": round(statistics.median(tn), 2), "pass": True})
# Sesión
for case, t in [("NO AUTH list", None), ("INVENTED token list", a["invented_token"])]:
    x = req("GET", "/api/v1/collaborators", t)
    rec(case, x, x["status"] == 401 and (x["content_type"] or "").startswith("application/problem+json") and x["body"].get("code") == a["unauth_code"] and "items" not in x["body"])
x = req("GET", f"/api/v1/collaborators/{own_id}"); rec("NO AUTH detail", x, x["status"] == 401 and x["body"].get("code") == a["unauth_code"])
x = req("GET", f"/api/v1/collaborators/{foreign_id}", a["invented_token"]); rec("INVENTED token detail (foreign id) -> 401 not 404", x, x["status"] == 401)
s = req("GET", "/api/auth/session", tok); rec("SESSION accepted before logout", s, s["status"] == 200)
lo = req("POST", "/api/auth/logout", tok); rec("LOGOUT", lo, lo["status"] in (200, 204))
x = req("GET", "/api/v1/collaborators", tok); rec("REVOKED token list", x, x["status"] == 401 and x["body"].get("code") == a["unauth_code"])
x = req("GET", f"/api/v1/collaborators/{own_id}", tok); rec("REVOKED token detail", x, x["status"] == 401)
# Vencida: forzar expires_at en la sesión de un token nuevo
tok2 = login(a["demo_email"])
c.execute("UPDATE sbx_b2b_sessions SET last_seen_at = now() - interval '2 hours', created_at = now() - interval '3 hours', expires_at = now() - interval '1 hour' WHERE revoked_at IS NULL")
x = req("GET", "/api/v1/collaborators", tok2); rec("EXPIRED token list", x, x["status"] == 401)
# Empresa vacía
te = login(a["empty_email"])
x = req("GET", "/api/v1/collaborators" + a["selector_query"], te); rec("EMPTY company -> 200 [] even with selector", x, x["status"] == 200 and x["body"] == {"items": []})
x = req("GET", f"/api/v1/collaborators/{own_id}", te); rec("EMPTY company cannot read company1 id", x, x["status"] == 404)
# CORS / cabeceras
x = req("OPTIONS", "/api/v1/collaborators", headers={"Origin": a["evil_origin"], "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"})
rec("CORS preflight from foreign origin", x, "Access-Control-Allow-Origin" not in x["headers"], "sin Access-Control-Allow-Origin")
x = req("GET", "/api/v1/collaborators", te, headers={"Origin": a["evil_origin"]})
rec("CORS simple GET foreign origin", x, "Access-Control-Allow-Origin" not in x["headers"])
res.append({"case": "response headers (list)", "headers": {k: v for k, v in x["headers"].items() if k.lower() in ("cache-control", "x-content-type-options", "content-type", "vary")}, "pass": True})
for r_ in res: r_.pop("headers", None) if isinstance(r_.get("headers"), dict) and r_["case"] != "response headers (list)" else None
json.dump({"reproducer": "backend_repro.py", "results": res, "all_pass": all(r_["pass"] for r_ in res)}, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)
print(json.dumps([(r_["case"], r_.get("status"), r_["pass"]) for r_ in res], ensure_ascii=False))
