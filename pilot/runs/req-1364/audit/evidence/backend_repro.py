"""Reproductor HTTP del login Saly contra el time-service local en base_commit.

Uso: AUDIT_LOCAL_PASSWORD=... python3 -I backend_repro.py <args.json> <salida.json> [fase]
fase: main (por defecto) | timing
La contraseña local de prueba llega solo por variable de entorno; los casos van en el JSON de argumentos.
Solo toca el Postgres local del sandbox (psql del JSON de argumentos).
"""
import json, os, re, statistics, subprocess, sys, time, urllib.request, urllib.error

args = json.load(open(sys.argv[1])); out_path = sys.argv[2]; phase = sys.argv[3] if len(sys.argv) > 3 else "main"
PW = os.environ["AUDIT_LOCAL_PASSWORD"]; B = args["base_url"]

def sql(q, *params):
    return subprocess.run(args["psql"] + [q], capture_output=True, text=True, check=True,
                          env={**os.environ, **{f"P{i}": str(p) for i, p in enumerate(params)}}).stdout.strip()

def call(method, path, body=None, headers=None, raw=None, ctype="application/json"):
    h = {"Content-Type": ctype, **(headers or {})}
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(B + path, data=data, method=method, headers=h)
    t0 = time.perf_counter()
    try:
        r = urllib.request.urlopen(req, timeout=30); st, rb, hd = r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        st, rb, hd = e.code, e.read(), dict(e.headers)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    try: js = json.loads(rb) if rb else None
    except Exception: js = {"_raw": rb.decode(errors="replace")[:200]}
    return {"status": st, "ms": ms, "body": js, "headers": {k: v for k, v in hd.items() if k.lower() in ("retry-after", "access-control-allow-origin", "access-control-allow-credentials")}}

def login(email, pw): return call("POST", "/api/saly/auth/login", {"email": email, "password": pw})
def ses(tok): return call("GET", "/api/saly/auth/session", headers={"Authorization": f"Bearer {tok}"})
def red(r):
    r = dict(r); b = r.get("body")
    if isinstance(b, dict) and b.get("session_token"):
        r["body"] = {**b, "session_token": "<redactado len=%d>" % len(b["session_token"])}
    return r
def reset(email):
    sql(f"DELETE FROM sbx_saly_login_attempts WHERE normalized_email = '{email}'")

res = {"phase": phase, "base_commit": args["base_commit"], "results": []}
def add(name, kind, data, verdict): res["results"].append({"case": name, "kind": kind, "data": data, "verdict": verdict})

if phase == "main":
    # 1. Éxito, sesión, reemplazo, fallo que no reemplaza, logout.
    a = login(args["active_email"], PW); t1 = (a["body"] or {}).get("session_token")
    s1 = ses(t1)
    bad = login(args["active_email"], args["wrong_password"]); s1b = ses(t1)
    b = login(args["active_email_variant"], PW); t2 = (b["body"] or {}).get("session_token")
    s_old = ses(t1); s_new = ses(t2)
    lo = call("POST", "/api/saly/auth/logout", headers={"Authorization": f"Bearer {t2}"}); s_after = ses(t2)
    rows = sql("SELECT count(*) FILTER (WHERE revoked_at IS NULL), count(*) FILTER (WHERE revoked_reason='REPLACED'), count(*) FILTER (WHERE revoked_reason='LOGOUT') FROM sbx_saly_sessions s JOIN sbx_saly_accounts a ON a.id=s.account_id WHERE a.email='%s'" % args["active_email"])
    add("session_lifecycle", "check", {"login": red(a), "session": s1["status"], "failed_login": bad["status"], "session_after_failed_login": s1b["status"],
        "login_variant_email": b["status"], "old_token": [s_old["status"], (s_old["body"] or {}).get("session_rejected")], "new_token": s_new["status"],
        "logout": lo["status"], "after_logout": [s_after["status"], (s_after["body"] or {}).get("session_rejected")], "db_active_replaced_logout": rows},
        "OK" if [a["status"], s1["status"], bad["status"], s1b["status"], b["status"], s_old["status"], s_new["status"], lo["status"], s_after["status"]] == [200, 200, 401, 200, 200, 401, 200, 204, 401] else "FAIL")
    tokcol = sql("SELECT count(*) FROM information_schema.columns WHERE table_name IN ('sbx_saly_sessions','sbx_saly_login_attempts') AND column_name ~ '(password|^token$)'")
    add("no_plain_token_or_password_columns", "check", {"columns_matching": tokcol}, "OK" if tokcol == "0" else "FAIL")
    # 2. Genericidad: inexistente, clave errada, inactiva, sin portal.
    sql("INSERT INTO sbx_saly_accounts (email, display_name, profile, status, portal_empresas, password_hash) SELECT '%s','Sin portal','%s','ACTIVE',false,password_hash FROM sbx_saly_accounts WHERE email='%s' ON CONFLICT DO NOTHING" % (args["no_portal_email"], args["no_portal_profile"], args["active_email"]))
    cases = {"missing": (args["missing_email"], args["wrong_password"]), "wrong_password": (args["second_email"], args["wrong_password"]),
             "inactive": (args["inactive_email"], PW), "no_portal": (args["no_portal_email"], PW)}
    seen = {}
    for k, (em, pw) in cases.items():
        r = login(em, pw); body = r["body"] or {}
        seen[k] = {"status": r["status"], "keys": sorted(body), "outcome": body.get("outcome"), "error_code": body.get("error_code")}
        reset(em.strip().lower())
    sig = {json.dumps({k: v for k, v in s.items()}, sort_keys=True) for s in seen.values()}
    add("generic_failure_same_response", "check", seen, "OK" if len(sig) == 1 else "FAIL")
    # 3. Bloqueo: 5 fallos 401, 6.º 429 con Retry-After; clave correcta también 429.
    reset(args["second_email"])
    lk = [login(args["second_email"], args["wrong_password"]) for _ in range(args["max_failures"] + 1)]
    ok_locked = login(args["second_email"], PW)
    att = sql("SELECT string_agg(outcome, ',' ORDER BY id) FROM sbx_saly_login_attempts WHERE normalized_email='%s'" % args["second_email"])
    add("lockout_threshold", "check", {"statuses": [r["status"] for r in lk], "retry_after": lk[-1]["headers"].get("Retry-After"),
        "correct_password_while_locked": ok_locked["status"], "attempt_outcomes": att},
        "OK" if [r["status"] for r in lk] == [401] * 5 + [429] and ok_locked["status"] == 429 else "FAIL")
    # 4. POSITIVO deriva del bloqueo: quinto fallo hace 3 min (bloqueo hasta +12 min) pero el primero salió de la ventana.
    def seed(email, offsets):
        reset(email)
        # Sin ingresos previos de la cuenta: el conteo solo mira fallos posteriores al último éxito.
        sql(f"DELETE FROM sbx_saly_sessions WHERE account_id IN (SELECT id FROM sbx_saly_accounts WHERE lower(email) = '{email}')")
        for m in offsets:
            sql(f"INSERT INTO sbx_saly_login_attempts (normalized_email, outcome, correlation_id, occurred_at) VALUES ('{email}','INVALID_CREDENTIALS','audit-seed', now() - interval '{m} minutes')")
    seed(args["drift_email"], args["drift_offsets_min_positive"])
    p = login(args["drift_email"], PW)
    add("POSITIVE_lock_released_before_lock_until", "positive",
        {"failure_offsets_min": args["drift_offsets_min_positive"], "expected_lock_until": "5.º fallo + 900 s = dentro de 12 min", "status": p["status"], "outcome": (p["body"] or {}).get("outcome")},
        "DEFECT" if p["status"] == 200 else "NO_DEFECT")
    seed(args["drift_email"], args["drift_offsets_min_negative"])
    n = login(args["drift_email"], PW)
    add("NEGATIVE_lock_holds_when_all_failures_in_window", "negative",
        {"failure_offsets_min": args["drift_offsets_min_negative"], "status": n["status"], "retry_after": n["headers"].get("Retry-After")},
        "CONTROL_OK" if n["status"] == 429 else "CONTROL_FAIL")
    reset(args["drift_email"])
    # 5. Sobre del error, trace_code y registro del intento.
    reset(args["lock_email"]); e = login(args["lock_email"], args["wrong_password"]); eb = e["body"] or {}
    row = sql("SELECT outcome, correlation_id FROM sbx_saly_login_attempts WHERE normalized_email='%s'" % args["lock_email"])
    add("error_envelope_and_attempt_row", "check", {"keys": sorted(eb), "trace_ok": bool(re.match(args["trace_pattern"], eb.get("trace_code", ""))),
        "attempt_row": row, "correlation_matches": row.endswith(eb.get("correlation_id", "?"))},
        "OK" if sorted(eb) == ["correlation_id", "error_code", "outcome", "trace_code"] and row.endswith(eb.get("correlation_id", "?")) else "FAIL")
    # 6. Peticiones fuera de esquema e inyección.
    out = {}
    out["empty_body"] = call("POST", "/api/saly/auth/login")["status"]
    out["broken_json"] = call("POST", "/api/saly/auth/login", raw=b"{no-json")["status"]
    out["missing_password"] = call("POST", "/api/saly/auth/login", {"email": args["missing_email"]})["status"]
    out["number_password"] = call("POST", "/api/saly/auth/login", {"email": args["missing_email"], "password": 123})["status"]
    out["array_body"] = call("POST", "/api/saly/auth/login", raw=b"[]")["status"]
    out["malformed_email"] = login(args["malformed_email"], args["wrong_password"])["status"]
    out["text_plain_content_type"] = call("POST", "/api/saly/auth/login", raw=b"email=a", ctype="text/plain")["status"]
    out["sqli_email"] = login(args["sqli_email"], args["wrong_password"])["status"]
    out["accounts_after_sqli"] = sql("SELECT count(*) FROM sbx_saly_accounts")
    add("schema_and_hostile_inputs", "observed", out, "OK" if all(v == 401 for k, v in out.items() if k not in ("accounts_after_sqli", "text_plain_content_type")) else "FAIL")
    # 7. CORS desde origen ajeno.
    pre = call("OPTIONS", "/api/saly/auth/login", headers={"Origin": args["evil_origin"], "Access-Control-Request-Method": "POST"})
    add("cors_foreign_origin", "check", {"status": pre["status"], "headers": pre["headers"]}, "OK" if "Access-Control-Allow-Origin" not in pre["headers"] else "FAIL")
    for em in (args["missing_email"], args["second_email"], args["lock_email"], args["inactive_email"], args["no_portal_email"], args["sqli_email"].lower()):
        reset(em)
elif phase == "timing":
    # Medianas de 401 por tipo de cuenta (enumeración por tiempo).
    t = {"missing": [], "wrong_password": []}
    for i in range(args["timing_rounds"]):
        login(args["missing_email"].replace("@", f"-{i}@"), args["wrong_password"])  # calentamiento
    for i in range(args["timing_rounds"]):
        r = login(args["missing_email"].replace("@", f"-t{i}@"), args["wrong_password"]); t["missing"].append(r["ms"])
        r = login(args["second_email"], args["wrong_password"]); t["wrong_password"].append(r["ms"])
        if i % 4 == 3: reset(args["second_email"])
    reset(args["second_email"])
    sql("DELETE FROM sbx_saly_login_attempts WHERE normalized_email LIKE 'no-existe-%'")
    med = {k: statistics.median(v) for k, v in t.items()}
    cost = sql("SELECT substr(password_hash,1,7) FROM sbx_saly_accounts WHERE email='%s'" % args["second_email"])
    add("timing_missing_vs_wrong_password", "measure", {"account_hash_prefix": cost, "median_ms": med, "samples_ms": t, "gap_ms": round(abs(med["missing"] - med["wrong_password"]), 1)},
        "TIMING_GAP" if abs(med["missing"] - med["wrong_password"]) >= 50 else "NO_GAP")
json.dump(res, open(out_path, "w"), ensure_ascii=False, indent=2)
print(json.dumps([[r["case"], r["verdict"]] for r in res["results"]], ensure_ascii=False))
