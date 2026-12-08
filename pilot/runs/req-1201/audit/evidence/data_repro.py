"""Reproductor DATA (auditoría): aplica V1+V2 del commit de cierre en un Postgres local,
prueba restricciones, rollback U2 y reaplicación. Argumentos en data_repro_args.json."""
import json, subprocess, sys, time
import psycopg2

args = json.load(open(sys.argv[1]))
out_path = sys.argv[2]
def src(p): return subprocess.run(["git", "show", f"{args['base_commit']}:{p}"], capture_output=True, check=True, text=True).stdout
conn = psycopg2.connect(args["dsn"]); conn.autocommit = True
cur = conn.cursor()
res = []
def step(name, sql, params=None, expect_ok=True):
    t = time.perf_counter()
    try:
        cur.execute(sql, params); ok, err = True, None
        rows = cur.fetchall() if cur.description else None
    except Exception as e:
        ok, err, rows = False, (getattr(e, "pgcode", None), str(e).splitlines()[0]), None
    r = {"case": name, "expect_ok": expect_ok, "ok": ok, "pass": ok == expect_ok, "error": err,
         "rows": [list(map(str, x)) for x in rows] if rows else rows, "ms": round((time.perf_counter() - t) * 1000, 2)}
    res.append(r); return r
cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
step("apply V1", src(args["v1"]))
for a in args["accounts"]:
    step("seed account " + a[0], "INSERT INTO sbx_b2b_accounts (email,password_hash,company_code,profile,status) VALUES (%s,%s,%s,%s,%s)", [a[0], args["bcrypt"], *a[1:]])
before = step("accounts before V2", "SELECT id,email,company_code,profile,status,created_at FROM sbx_b2b_accounts ORDER BY id")["rows"]
step("apply V2", src(args["v2"]))
after = step("accounts after V2", "SELECT id,email,company_code,profile,status,created_at FROM sbx_b2b_accounts ORDER BY id")["rows"]
res.append({"case": "accounts unchanged by V2", "pass": before == after})
step("seed: companies", "SELECT code FROM sbx_companies ORDER BY code")
step("seed: collaborators per company", "SELECT c.code, count(*), sum((k.status='INACTIVO')::int) FROM sbx_collaborators k JOIN sbx_companies c ON c.id=k.company_id GROUP BY c.code ORDER BY 1")
step("seed: salary type", "SELECT data_type, numeric_precision, numeric_scale FROM information_schema.columns WHERE table_name='sbx_collaborators' AND column_name='monthly_salary'")
c1 = "(SELECT id FROM sbx_companies WHERE code=%s)"
ins = "INSERT INTO sbx_collaborators (company_id,document_number,full_name,monthly_salary,status) VALUES (" + c1 + ",%s,'Prueba Auditor',%s,%s)"
step("NEG duplicate company code", "INSERT INTO sbx_companies (code,legal_name) VALUES (%s,'X')", [args["company1"]], False)
step("NEG account with missing company", "INSERT INTO sbx_b2b_accounts (email,password_hash,company_code,profile,status) VALUES ('x@sandbox.test',%s,%s,'SBX_B2B_OPERADOR','ACTIVE')", [args["bcrypt"], args["missing_company"]], False)
step("POS account with existing company", "INSERT INTO sbx_b2b_accounts (email,password_hash,company_code,profile,status) VALUES ('y@sandbox.test',%s,%s,'SBX_B2B_OPERADOR','ACTIVE') RETURNING id", [args["bcrypt"], args["company2"]])
step("NEG duplicate document same company", ins, [args["company1"], args["dup_doc"], "100.00", "ACTIVO"], False)
step("POS same document other company", ins, [args["company2"], "90000002", "100.00", "ACTIVO"])
step("NEG salary zero", ins, [args["company1"], args["new_doc"], "0", "ACTIVO"], False)
step("NEG salary negative", ins, [args["company1"], args["new_doc"], "-1", "ACTIVO"], False)
step("NEG salary NaN", ins, [args["company1"], args["new_doc"], "NaN", "ACTIVO"], False)
step("NEG status other", ins, [args["company1"], args["new_doc"], "100.00", "ACTIVE"], False)
step("NEG company missing", "INSERT INTO sbx_collaborators (company_id,document_number,full_name,monthly_salary,status) VALUES (999999,%s,'X',100,'ACTIVO')", [args["new_doc"]], False)
step("OBS salary three decimals rounded", ins + " RETURNING monthly_salary::text", [args["company1"], args["new_doc"], "100.005", "ACTIVO"])
step("apply U2", src(args["u2"]))
step("tables after U2", "SELECT to_regclass('sbx_companies')::text, to_regclass('sbx_collaborators')::text, (SELECT count(*) FROM pg_constraint WHERE conrelid='sbx_b2b_accounts'::regclass AND contype='f')")
step("accounts after U2", "SELECT count(*) FROM sbx_b2b_accounts")
step("reapply V2", src(args["v2"]))
step("seed after reapply", "SELECT count(*) FROM sbx_collaborators")
json.dump({"reproducer": "data_repro.py", "postgres": cur.connection.server_version, "results": res,
           "all_pass": all(r["pass"] for r in res)}, open(out_path, "w"), indent=1, ensure_ascii=False)
print(json.dumps([(r["case"], r["pass"], r.get("error")) for r in res], ensure_ascii=False, indent=0))
