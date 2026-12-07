"""Reproductor del rollback con Flyway (auditoría): U2 del commit de cierre sobre la base que
Flyway gestiona, reinicio del servicio y listado. Control: retirar además la fila de historial."""
import json, os, subprocess, sys, time, urllib.request, urllib.error
import psycopg2, bcrypt
a = json.load(open(sys.argv[1]))
# Contraseña local de prueba: solo por variable de entorno, nunca en el repo.
PW = __import__("os").environ[a["password_env"]]
PW_HASH = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(10)).decode(); out = []
def sql(q, p=None):
    c = psycopg2.connect(a["dsn"]); c.autocommit = True; cur = c.cursor(); cur.execute(q, p)
    r = cur.fetchall() if cur.description else None; c.close(); return r
def u2(): sql(subprocess.run(["git", "show", f"{a['base_commit']}:{a['u2']}"], capture_output=True, check=True, text=True).stdout)
def start():
    subprocess.run(["pkill", "-f", os.path.basename(a["jar"])]); time.sleep(3)
    env = dict(os.environ, DB_USERNAME="pilot", DB_PASSWORD="pilot", APP_AUTH_DEFAULT_PASSWORD_BCRYPT=PW_HASH)
    log = open("/tmp/rollback_app.log", "w")
    subprocess.Popen(["java", "-jar", a["jar"], "--server.port=" + a["port"]], env=env, stdout=log, stderr=log)
    for _ in range(60):
        time.sleep(1)
        try: urllib.request.urlopen(a["base_url"] + "/api/auth/session"); break
        except urllib.error.HTTPError: break
        except Exception: pass
    return [l.strip()[-90:] for l in open("/tmp/rollback_app.log") if "DbMigrate" in l]
def call(path, tok=None, body=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = tok
    r = urllib.request.Request(a["base_url"] + path, data=json.dumps(body).encode() if body else None, headers=h, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(r) as x: return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
def listing():
    st, b = call("/api/auth/login", body={"email": a["demo_email"], "password": PW})
    s, body = call("/api/v1/collaborators", "Bearer " + b["token"])
    return s, (len(body["items"]) if isinstance(body, dict) and "items" in body else body)
def state(): return {"tables": sql("SELECT to_regclass('sbx_companies')::text, to_regclass('sbx_collaborators')::text")[0],
                     "history_v": sql("SELECT count(*) FROM flyway_schema_history WHERE version=%s", [a["flyway_version"]])[0][0]}
# Limpieza: quitar la cuenta de prueba del reproductor backend (empresa fuera del seed de V2)
sql("DELETE FROM sbx_b2b_sessions WHERE account_id IN (SELECT id FROM sbx_b2b_accounts WHERE email=%s)", [a["cleanup_email"]])
sql("DELETE FROM sbx_b2b_login_attempts WHERE email_normalized=%s", [a["cleanup_email"]])
sql("DELETE FROM sbx_b2b_accounts WHERE email=%s", [a["cleanup_email"]])
# Positivo: rollback documentado (solo U2) y reinicio
if state()["tables"][1] is not None: u2()
st0 = state(); mig = start(); st1 = state(); s, items = listing()
out.append({"case": "POSITIVE U2 only then restart", "after_u2": st0, "flyway": mig, "after_restart": st1, "list_status": s, "list_body": items,
            "defect_reproduced": st1["tables"][1] is None and s != 200})
# Negativo: U2 + retirar la fila de historial V2 → Flyway reaplica
sql("DELETE FROM flyway_schema_history WHERE version=%s", [a["flyway_version"]])
mig = start(); st2 = state(); s, items = listing()
out.append({"case": "NEGATIVE U2 plus history row removed then restart", "flyway": mig, "after_restart": st2, "list_status": s, "list_items": items,
            "reapplied": st2["tables"][1] is not None and s == 200})
json.dump({"reproducer": "rollback_repro.py", "results": out}, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)
print(json.dumps(out, ensure_ascii=False))
