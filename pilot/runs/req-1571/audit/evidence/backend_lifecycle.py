#!/usr/bin/env python3
"""req-1571 audit: database outage and V4 rollback/reapply, only on the local throwaway Postgres.

Usage (repo root): SBX_AUDIT_PW=... python3 -I backend_lifecycle.py <args.json> <out.json>
"""
import json, os, signal, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

A = json.load(open(sys.argv[1])); PW = os.environ["SBX_AUDIT_PW"]; results = []


def call(path, token=None, body=None):
    h = {"Authorization": "Bearer " + token} if token else {}
    data = json.dumps(body).encode() if body else None
    if data: h["Content-Type"] = "application/json"
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(urllib.request.Request(A["base_url"] + path, data=data, headers=h), timeout=70) as x:
            s, b = x.status, json.loads(x.read())
    except urllib.error.HTTPError as e:
        s, b = e.code, json.loads(e.read())
    return s, b, round(time.perf_counter() - t0, 1)


def sql(*a): return subprocess.run(A["psql"] + list(a), capture_output=True, text=True, check=True).stdout.strip()
def run(c): subprocess.run(c, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def add(name, ok, **o): results.append({"name": name, "as_expected": bool(ok), "observed": o}); print("ok  " if ok else "DIFF", name, o)


tok = call(A["login"], body={"email": A["email"], "password": PW})[1]["session_token"]
s, b, t = call(A["home"], tok); add("control_home_with_database", s == 200, status=s, seconds=t)
run(A["db_stop"])
try:
    # One burst: calls that take a just-broken pooled connection fail at once, the rest wait for the pool timeout.
    ops = ("home", "context", "session") * 10
    with ThreadPoolExecutor(len(ops)) as ex:
        burst = list(zip(ops, ex.map(lambda k: call(A[k], tok), ops)))
finally:
    run(A["db_start"])
for op, status, key, value in (("home", 503, "error_code", A["load_error"]), ("context", 500, "error_code", A["unexpected_error"]), ("session", 401, "session_rejected", "INVALID")):
    got = [x for k, x in burst if k == op]
    secs = sorted(x[2] for x in got)
    add(op + "_database_down", all(x[0] == status and x[1].get(key) == value for x in got), calls=len(got), statuses=sorted({x[0] for x in got}), code=sorted({str(x[1].get(key)) for x in got}), seconds_min=secs[0], seconds_max=secs[-1])
time.sleep(2)
s, b, t = call(A["session"], tok); add("session_still_valid_after_recovery", s == 200, status=s)

before = sql("-c", "SELECT count(*) FROM sbx_saly_accounts")
sql("-f", A["rollback"])
left = [x for x in A["v4_tables"] if sql("-c", f"SELECT to_regclass('{x}') IS NOT NULL") == "t"]
versions = sql("-c", "SELECT string_agg(version, ',' ORDER BY installed_rank) FROM flyway_schema_history")
add("rollback_removes_only_v4", not left and versions == "1,2,3" and sql("-c", "SELECT count(*) FROM sbx_saly_accounts") == before, tables_left=left, versions=versions, accounts=before)
os.kill(int(open(A["app_pid_file"]).read()), signal.SIGTERM); time.sleep(3)
run(A["app_start"])
versions = sql("-c", "SELECT string_agg(version, ',' ORDER BY installed_rank) FROM flyway_schema_history")
s, b, _ = call(A["home"], tok)
add("reapply_v4_restores_seed", versions == "1,2,3,4" and s == 200 and [x["count"] for x in b["tasks"]] == [4, 3] and len(b["recent_operations"]) == 3, versions=versions, status=s)
rls = sql("-c", "SELECT count(*) FROM pg_class WHERE relname IN (" + ",".join(f"'{x}'" for x in A["v4_tables"]) + ") AND relrowsecurity")
public = sql("-c", "SELECT count(*) FROM information_schema.role_table_grants WHERE grantee='PUBLIC' AND table_name IN (" + ",".join(f"'{x}'" for x in A["v4_tables"]) + ")")
add("rls_on_and_no_public_grants", rls == "6" and public == "0", rls_tables=rls, public_grants=public)
json.dump({"base_commit": A["base_commit"], "results": results}, open(sys.argv[2], "w"), ensure_ascii=False, indent=2)
