"""Ciclo arranque (Flyway V1+V2) -> rollback(s) -> reinicio, con el jar del commit de cierre y Postgres local.

Uso: AUDIT_LOCAL_PASSWORD=... AUDIT_LOCAL_BCRYPT=... AUDIT_DB_PASSWORD=... python3 -I rollback_repro.py <args.json> <salida.json>
Cada caso parte de una base vacía recreada. Solo toca la base local del auditor.
"""
import json, os, subprocess, sys, time, urllib.request, urllib.error
a = json.load(open(sys.argv[1])); out = {"base_commit": a["base_commit"], "results": []}
def sql(q, user=None, db=None):
    r = subprocess.run(a["psql"] + ["-U", user or a["app_user"], db or a["db"], "-tAc", q], capture_output=True, text=True)
    return (r.stdout.strip() or r.stderr.strip()).splitlines()
def run_file(name, single):
    cmd = a["psql"] + ["-U", a["app_user"], a["db"], "-v", "ON_ERROR_STOP=1"] + (["--single-transaction"] if single else []) + ["-f", os.path.join(a["rollback_dir"], a[name])]
    r = subprocess.run(cmd, capture_output=True, text=True); return {"file": a[name], "exit": r.returncode, "stderr_first": (r.stderr.strip().splitlines() or [""])[0][-160:]}
def start():
    env = dict(os.environ, APP_AUTH_DEFAULT_PASSWORD_BCRYPT=os.environ["AUDIT_LOCAL_BCRYPT"], DB_URL=f"jdbc:postgresql://127.0.0.1:55432/{a['db']}", DB_USERNAME=a["app_user"], DB_PASSWORD=os.environ["AUDIT_DB_PASSWORD"])
    log = open("/var/tmp/audpg/rollback_svc.log", "w"); p = subprocess.Popen(["java", "-jar", a["jar"], f"--server.port={a['port']}"], env=env, stdout=log, stderr=subprocess.STDOUT)
    t0 = time.time()
    while time.time() - t0 < 60:
        if p.poll() is not None: return p, {"started": False, "exit": p.returncode, "secs": round(time.time() - t0, 1)}
        if "Started TimeServiceApplication" in open("/var/tmp/audpg/rollback_svc.log").read(): return p, {"started": True, "secs": round(time.time() - t0, 1)}
        time.sleep(0.5)
    return p, {"started": False, "timeout": True}
def flyway_lines():
    return [l.split(": ", 1)[-1][:140] for l in open("/var/tmp/audpg/rollback_svc.log") if any(k in l for k in ("Migrating schema", "Successfully applied", "up to date", "Validate failed", "Detected"))]
def login():
    req = urllib.request.Request(f"http://127.0.0.1:{a['port']}/api/auth/login", data=json.dumps({"email": a["demo_email"], "password": os.environ["AUDIT_LOCAL_PASSWORD"]}).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try: return urllib.request.urlopen(req, timeout=15).status
    except urllib.error.HTTPError as e: return e.code
    except Exception as e: return type(e).__name__
for c in a["cases"]:
    subprocess.run(["pkill", "-f", os.path.basename(a["jar"])]); time.sleep(2)
    sql(f"DROP DATABASE IF EXISTS {a['db']} WITH (FORCE)", a["admin_user"], "postgres"); sql(f"CREATE DATABASE {a['db']} OWNER {a['app_user']}", a["admin_user"], "postgres")
    p, s1 = start(); first_login = login(); p.terminate(); p.wait()
    steps = [run_file(n, c["single_transaction"]) for n in c["rollbacks"]]
    after = {"history": sql("SELECT version FROM flyway_schema_history ORDER BY installed_rank"), "tables": sql("SELECT to_regclass('sbx_b2b_accounts') IS NOT NULL, to_regclass('sbx_b2b_sessions') IS NOT NULL, to_regclass('sbx_companies') IS NOT NULL")}
    p, s2 = start(); second_login = login() if s2.get("started") else None; fl = flyway_lines(); p.terminate(); p.wait()
    out["results"].append({"case": c["case"], "first_start": s1, "first_login": first_login, "rollback_steps": steps, "after_rollback": after, "restart": s2, "restart_flyway": fl, "login_after_restart": second_login})
json.dump(out, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
for r in out["results"]: print(r["case"], r["rollback_steps"], r["after_rollback"], r["restart"], r["login_after_restart"])
