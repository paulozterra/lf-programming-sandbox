"""Reproduce the persisted lockout window of SbxB2bLoginService at base_commit.

Extracts the literal failure-count SQL from the Java source, applies the literal
migration to a local throwaway Postgres 16 and evaluates the query minute by minute.
Compares against the legacy AuthService policy (lockedUntil = 5th failure + lock_minutes).
Usage: python3 lock_repro.py <args.json> <psql-conn-args...>
"""
import json, re, subprocess, sys

args = json.load(open(sys.argv[1]))
conn = sys.argv[2:]
show = lambda p: subprocess.run(["git", "show", f"{args['base_commit']}:{p}"], capture_output=True, text=True, check=True).stdout
java = show(args["service"])
block = java[java.index('jdbc.queryForObject(\n                "SELECT count(*)'):]
block = block[: block.index("Long.class")]
query = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', block))
_n = iter(range(1, 10))
pg_query = re.sub(r"\?", lambda _m: f"${next(_n)}", query)  # JDBC ? -> Postgres $n
def psql(sql):
    return subprocess.run(["psql", *conn, "-v", "ON_ERROR_STOP=1", "-tAq", "-c", sql], capture_output=True, text=True, check=True).stdout.strip()
psql("DROP SCHEMA IF EXISTS audit CASCADE; CREATE SCHEMA audit;")
subprocess.run(["psql", *conn, "-v", "ON_ERROR_STOP=1", "-q", "-c", "SET search_path=audit;" + show(args["migration"])], check=True, capture_output=True, text=True)
email = args["email"]
acc = args["account_insert_values"]
base = "2026-12-01 10:00:00+00"
out = {"query_literal": query, "cases": []}
for case in args["cases"]:
    psql("SET search_path=audit; TRUNCATE sbx_b2b_login_attempts, sbx_b2b_sessions, sbx_b2b_accounts RESTART IDENTITY CASCADE;"
         f"INSERT INTO sbx_b2b_accounts(email,password_hash,company_code,profile,status) VALUES ('{email}','{args['fake_hash']}','{acc['company_code']}','{acc['profile']}','{acc['status']}');")
    for m in case["failure_minutes"]:
        psql(f"SET search_path=audit; INSERT INTO sbx_b2b_login_attempts(account_id,email_normalized,outcome,correlation_id,created_at) VALUES (1,'{email}','INVALID_CREDENTIALS','c-{m}', timestamptz '{base}' + interval '{m} minutes');")
    last = max(case["failure_minutes"])
    legacy_until = last + args["lock_minutes"]
    unlocked_at = None
    samples = []
    t = last + 0.05
    while t <= last + args["lock_minutes"] + 1:
        sql = ("SET search_path=audit; PREPARE q(text, timestamptz, bigint) AS " + pg_query + ";"
               f" EXECUTE q('{email}', timestamptz '{base}' + interval '{t} minutes' - interval '{args['lock_minutes']} minutes', 1);")
        n = int(psql(sql).splitlines()[-1])
        locked = n >= args["max_failures"]
        if round(t, 2) in (round(last + 0.05, 2), round(last + 3.55, 2), round(legacy_until - 0.05, 2)):
            samples.append({"minute": round(t, 2), "failures_counted": n, "locked": locked})
        if not locked and unlocked_at is None:
            unlocked_at = round(t, 2)
        t += 0.05
    out["cases"].append({
        "case": case["case"], "failure_minutes": case["failure_minutes"],
        "locked_right_after_last_failure": samples[0]["locked"],
        "persisted_unlocks_at_minute": unlocked_at,
        "persisted_lock_duration_min": None if unlocked_at is None else round(unlocked_at - last, 2),
        "legacy_unlocks_at_minute": legacy_until,
        "legacy_lock_duration_min": args["lock_minutes"],
        "samples": samples,
    })
print(json.dumps(out, ensure_ascii=False, indent=1))
