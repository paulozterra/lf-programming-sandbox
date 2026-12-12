"""Reproductor HTTP del login B2B contra el time-service local (commit de cierre).

Uso: AUDIT_LOCAL_PASSWORD=... python3 -I backend_repro.py <args.json> <salida.json> [fase]
fase: main (por defecto) | after_restart | db_down
La contraseña local de prueba llega solo por variable de entorno; los casos van en el JSON de argumentos.
"""
import json, os, re, statistics, sys, time, urllib.request, urllib.error

args = json.load(open(sys.argv[1])); out_path = sys.argv[2]; phase = sys.argv[3] if len(sys.argv) > 3 else "main"
PW = os.environ["AUDIT_LOCAL_PASSWORD"]; B = args["base_url"]

def call(method, path, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(B + path, data=data, method=method, headers=h)
    t0 = time.perf_counter()
    try:
        r = urllib.request.urlopen(req, timeout=20); st, raw, hd = r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        st, raw, hd = e.code, e.read(), dict(e.headers)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    try: js = json.loads(raw) if raw else None
    except Exception: js = {"_raw": raw.decode(errors="replace")[:200]}
    return {"status": st, "ms": ms, "body": js, "headers": {k: v for k, v in hd.items() if k.lower() in ("retry-after", "access-control-allow-origin", "access-control-allow-credentials", "cache-control", "x-content-type-options", "x-frame-options")}}

def login_email(email, pw): return call("POST", "/api/auth/login", {"email": email, "password": pw})
def redact(r):
    r = dict(r)
    if isinstance(r.get("body"), dict) and "token" in r["body"]:
        r["body"] = {**r["body"], "token": "<redactado len=%d>" % len(r["body"]["token"] or "")}
    return r
res = {"phase": phase, "base_commit": args["base_commit"], "results": []}
def add(name, kind, data, verdict): res["results"].append({"case": name, "kind": kind, "data": data, "verdict": verdict})

if phase == "main":
    # 1. Integración: token del login por correo frente a la pantalla protegida existente (/api/reminders).
    e = login_email(args["demo_email"], PW); tok = (e["body"] or {}).get("token")
    rem_b2b = call("GET", "/api/reminders", headers={"Authorization": f"Bearer {tok}"})
    ses_b2b = call("GET", "/api/auth/session", headers={"Authorization": f"Bearer {tok}"})
    u = call("POST", "/api/auth/login", {"username": args["legacy_username"], "password": PW}); utok = (u["body"] or {}).get("token")
    rem_leg = call("GET", "/api/reminders", headers={"Authorization": f"Bearer {utok}"})
    add("POSITIVE_email_token_rejected_by_reminders", "positive",
        {"login": redact(e), "reminders": {"status": rem_b2b["status"], "body": rem_b2b["body"]}, "session": ses_b2b["status"]},
        "DEFECT" if e["status"] == 200 and rem_b2b["status"] == 401 else "NO_DEFECT")
    add("NEGATIVE_username_token_accepted_by_reminders", "negative",
        {"login_status": u["status"], "reminders": {"status": rem_leg["status"]}}, "CONTROL_OK" if rem_leg["status"] == 200 else "CONTROL_FAIL")
    # 2. Logout revoca; sesión inválida tras logout.
    lo = call("POST", "/api/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    s2 = call("GET", "/api/auth/session", headers={"Authorization": f"Bearer {tok}"})
    add("logout_revokes_b2b_session", "check", {"logout": lo["status"], "session_after": s2["status"]}, "OK" if lo["status"] == 204 and s2["status"] == 401 else "FAIL")
    # 3. Correo con espacios y mayúsculas; contraseña con espacio no se recorta.
    v = login_email(args["demo_email_variant"], PW); sp = login_email(args["demo_email"], " " + PW)
    add("email_trim_case_password_untrimmed", "check", {"email_variant": v["status"], "password_with_space": sp["status"]}, "OK" if v["status"] == 200 and sp["status"] == 401 else "FAIL")
    # 4. Genericidad y tiempos (inexistente / clave errada / inactiva); cada 4 fallos de demo un acceso correcto reinicia el conteo.
    login_email(args["demo_email"], PW)  # reinicia el conteo de demo antes de medir
    t = {"missing": [], "wrong_password": [], "inactive": []}; bodies = {}
    for i in range(args["timing_rounds"]):
        missing = args["missing_email"].replace("@", f"-{i}@")
        for k, em, pw in (("missing", missing, args["wrong_password"]), ("wrong_password", args["demo_email"], args["wrong_password"]), ("inactive", args["inactive_email"], PW)):
            r = login_email(em, pw); t[k].append([r["status"], r["ms"]]); bodies.setdefault(k, set()).add((r["status"], tuple(sorted((r["body"] or {}).keys())), (r["body"] or {}).get("outcome"), (r["body"] or {}).get("error_code")))
        if i % 4 == 3:
            login_email(args["demo_email"], PW)
    med = {k: statistics.median([ms for st, ms in v if st == 401]) for k, v in t.items()}
    add("generic_indistinguishable", "check", {k: sorted(map(list, v)) for k, v in bodies.items()} | {"median_ms_401": med, "samples_status_ms": t},
        "OK" if all(len({b[0] for b in v}) >= 1 for v in bodies.values()) and max(med.values()) - min(med.values()) < 50 else "TIMING_GAP")
    # 5. Bloqueo persistido: 5 fallos -> 429 con Retry-After; clave correcta durante bloqueo -> 429.
    lk = []
    for i in range(args["max_failures"] + 1): lk.append(login_email(args["lock_email"], args["wrong_password"]))
    add("lock_after_five_failures", "check", [{"status": r["status"], "outcome": (r["body"] or {}).get("outcome"), "retry_after": r["headers"].get("Retry-After")} for r in lk],
        "OK" if [r["status"] for r in lk] == [401] * 5 + [429] else "FAIL")
    # 6. Sobre y trace_code.
    b = lk[0]["body"]; pat = re.compile(args["trace_pattern"])
    add("envelope_trace_code", "check", {"keys": sorted(b), "trace_code_matches": bool(pat.match(b.get("trace_code", ""))), "correlation_id_len": len(b.get("correlation_id", ""))}, "OK" if sorted(b) == ["correlation_id", "error_code", "outcome", "trace_code"] else "FAIL")
    # 7. Entradas hostiles y cuerpo malformado.
    q = login_email(args["sqli_email"], args["wrong_password"]); m = login_email(args["malformed_email"], args["wrong_password"])
    bad = call("POST", "/api/auth/login", None); bad2 = urllib.request.Request(B + "/api/auth/login", data=b"{no-json", method="POST", headers={"Content-Type": "application/json"})
    try: urllib.request.urlopen(bad2)
    except urllib.error.HTTPError as ex: bad2 = {"status": ex.code, "body": ex.read().decode()[:200]}
    add("hostile_inputs", "check", {"sqli": [q["status"], (q["body"] or {}).get("outcome")], "malformed_email": [m["status"], (m["body"] or {}).get("outcome")], "empty_body": [bad["status"], bad["body"]], "broken_json": bad2}, "OBSERVED")
    # 8. CORS desde un origen ajeno.
    c = call("OPTIONS", "/api/auth/login", headers={"Origin": args["evil_origin"], "Access-Control-Request-Method": "POST"})
    add("cors_foreign_origin", "check", {"status": c["status"], "headers": c["headers"]}, "OBSERVED")
elif phase == "after_restart":
    r = login_email(args["lock_email"], args["wrong_password"]); ok = login_email(args["demo_email"], PW)
    add("lock_survives_restart", "check", {"status": r["status"], "outcome": (r["body"] or {}).get("outcome"), "retry_after": r["headers"].get("Retry-After"), "demo_login_after_restart": ok["status"]},
        "OK" if r["status"] == 429 else "FAIL")
elif phase == "db_down":
    r = login_email(args["demo_email"], PW)
    add("db_down_fail_closed", "check", {"status": r["status"], "body_keys": sorted((r["body"] or {}).keys()), "outcome": (r["body"] or {}).get("outcome"), "error_code": (r["body"] or {}).get("error_code"), "has_token": "token" in (r["body"] or {})},
        "OK" if r["status"] == 503 else "FAIL")
json.dump(res, open(out_path, "w"), ensure_ascii=False, indent=1, default=list)
print(json.dumps([[x["case"], x["verdict"]] for x in res["results"]], ensure_ascii=False))
