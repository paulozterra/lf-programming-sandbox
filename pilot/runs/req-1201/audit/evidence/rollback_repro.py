"""Reproductor del rollback con Flyway (auditoría req-1201): verifica la corrección de U2.
Positivo: base nueva, el servicio aplica V1+V2 con Flyway, U2 del commit de cierre, reinicio:
Flyway reaplica V2 y el listado vuelve a 200. Control: el U2 anterior (sin el paso de historial)
en el mismo ciclo no reaplica V2. Observaciones: U2 dos veces y U2 sin tabla de historial.
Argumentos en rollback_repro_args.json; contraseña local solo por variable de entorno."""
import json, os, subprocess, sys, time, urllib.request, urllib.error
import psycopg2, bcrypt
a = json.load(open(sys.argv[1]))
PW = os.environ[a["password_env"]]
PW_HASH = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(10)).decode(); out = []
def sql(q, p=None, dsn=None):
    c = psycopg2.connect(dsn or a["dsn"]); c.autocommit = True; cur = c.cursor()
    try:
        cur.execute(q, p); r = cur.fetchall() if cur.description else None; return {"ok": True, "rows": r}
    except Exception as e:
        return {"ok": False, "error": [getattr(e, "pgcode", None), str(e).splitlines()[0]]}
    finally: c.close()
def src(commit, path): return subprocess.run(["git", "show", f"{commit}:{path}"], capture_output=True, check=True, text=True).stdout
def reset(): sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
def start():
    subprocess.run(["pkill", "-f", os.path.basename(a["jar"])]); time.sleep(3)
    env = dict(os.environ, DB_USERNAME="pilot", DB_PASSWORD="pilot", APP_AUTH_DEFAULT_PASSWORD_BCRYPT=PW_HASH)
    log = open("/tmp/rollback_app.log", "w"); t = time.perf_counter()
    subprocess.Popen(["java", "-jar", a["jar"], "--server.port=" + a["port"]], env=env, stdout=log, stderr=log)
    up = False
    for _ in range(90):
        time.sleep(1)
        try: urllib.request.urlopen(a["base_url"] + "/api/auth/session"); up = True; break
        except urllib.error.HTTPError: up = True; break
        except Exception: pass
    lines = [l.strip()[-110:] for l in open("/tmp/rollback_app.log") if "DbMigrate" in l or "FlywayException" in l or "APPLICATION FAILED" in l]
    return {"up": up, "start_s": round(time.perf_counter() - t, 1), "flyway": lines}
def call(path, tok=None, body=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = tok
    r = urllib.request.Request(a["base_url"] + path, data=json.dumps(body).encode() if body else None, headers=h, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(r) as x: return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
    except Exception as e: return None, str(e)[:80]
def listing():
    st, b = call("/api/auth/login", body={"email": a["demo_email"], "password": PW})
    if st != 200: return st, b
    s, body = call("/api/v1/collaborators", "Bearer " + b["token"])
    return s, ([i["full_name"] for i in body["items"]] if isinstance(body, dict) and "items" in body else body)
def state():
    r = sql("SELECT to_regclass('sbx_companies')::text, to_regclass('sbx_collaborators')::text, "
            "(SELECT count(*) FROM pg_constraint WHERE conrelid='sbx_b2b_accounts'::regclass AND contype='f'), "
            "(SELECT count(*) FROM flyway_schema_history WHERE version=%s), "
            "(SELECT string_agg(version||':'||success, ',' ORDER BY installed_rank) FROM flyway_schema_history)", [a["flyway_version"]])
    return r["rows"][0] if r["ok"] else r
def accounts(): return sql("SELECT id,email,company_code,profile,status,created_at::text FROM sbx_b2b_accounts ORDER BY id")["rows"]
def cycle(label, commit):
    reset(); s0 = start(); st0 = state(); l0 = listing(); acc0 = accounts()
    u = sql(src(commit, a["u2"])); st1 = state(); acc1 = accounts()
    s1 = start(); st2 = state(); l1 = listing()
    return {"case": label, "u2_commit": commit, "first_start": s0, "state_before_u2": st0, "list_before_u2": l0,
            "u2_exec": u, "state_after_u2": st1, "accounts_unchanged_by_u2": acc0 == acc1,
            "restart": s1, "state_after_restart": st2, "list_after_restart": l1,
            "reapplied": st2[1] is not None and l1[0] == 200}
t = time.perf_counter()
pos = cycle("POSITIVE U2 de cierre (01b82339) y reinicio", a["base_commit"])
pos["fix_verified"] = pos["reapplied"] and pos["state_after_u2"][3] == 0 and pos["accounts_unchanged_by_u2"]
out.append(pos)
neg = cycle("CONTROL U2 anterior (fe050bb0) y reinicio", a["previous_commit"])
neg["defect_present_in_previous"] = not neg["reapplied"]
out.append(neg)
# Observación: segunda ejecución de U2 (no idempotente) y U2 sobre una base sin historial de Flyway
reset(); start(); sql(src(a["base_commit"], a["u2"]))
out.append({"case": "OBS U2 ejecutado dos veces", "second_exec": sql(src(a["base_commit"], a["u2"]))})
reset(); sql(src(a["base_commit"], a["v1"])); sql(src(a["base_commit"], a["v2"]))
out.append({"case": "OBS U2 sin tabla flyway_schema_history", "u2_exec": sql(src(a["base_commit"], a["u2"])),
            "tables": sql("SELECT to_regclass('sbx_companies')::text, to_regclass('sbx_collaborators')::text")["rows"][0]})
# Observación: cuenta con empresa fuera de la semilla creada tras U2 (FK ya retirada) y reinicio
reset(); start(); sql(src(a["base_commit"], a["u2"]))
ins = sql("INSERT INTO sbx_b2b_accounts (email,password_hash,company_code,profile,status) VALUES (%s,%s,%s,'SBX_B2B_OPERADOR','ACTIVE')",
          [a["orphan_email"], PW_HASH, a["orphan_company"]])
r = start(); out.append({"case": "OBS cuenta con empresa fuera de la semilla creada tras U2, luego reinicio", "insert": ins,
                         "restart": r, "state": state(), "list": listing()})
subprocess.run(["pkill", "-f", os.path.basename(a["jar"])])
json.dump({"reproducer": "rollback_repro.py", "total_s": round(time.perf_counter() - t, 1), "results": out},
          open(sys.argv[2], "w"), indent=1, ensure_ascii=False, default=str)
print(json.dumps(out, ensure_ascii=False, default=str)[:4000])
