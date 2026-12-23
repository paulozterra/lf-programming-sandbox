#!/usr/bin/env python3
"""req-1571 audit: context and home API over HTTP against the closing jar and a local Postgres.

Usage: SBX_AUDIT_PW=<local throwaway password> python3 -I backend_repro.py <args.json> <out.json>
The password is never written to the output. Rows added are removed at the end.
"""
import json, os, re, subprocess, sys, time, urllib.error, urllib.request

A = json.load(open(sys.argv[1]))
PW = os.environ["SBX_AUDIT_PW"]
TRACE = re.compile(A["trace_pattern"])
results = []


def sql(q):
    return subprocess.run(A["psql"] + [q], capture_output=True, text=True, check=True).stdout.strip()


def call(path, token=None, method="GET", body=None, headers=None):
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(A["base_url"] + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=40) as x:
            raw, status, hd = x.read(), x.status, x.headers
    except urllib.error.HTTPError as e:
        raw, status, hd = e.read(), e.code, e.headers
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode("utf-8", "replace")[:200]
    return status, parsed, hd


def login(who):
    s, b, _ = call(A["login_path"], method="POST", body={"email": A["accounts"][who], "password": PW})
    assert s == 200, s
    return b["session_token"]


def add(name, ok, **observed):
    results.append({"name": name, "as_expected": bool(ok), "observed": observed})


def home(tok, corp, comp):
    return call(f"{A['home_path']}?corporation={corp}&company={comp}", tok)


tok = {w: login(w) for w in A["accounts"]}

# 0-2 context by profile
for w in A["accounts"]:
    s, b, _ = call(A["context_path"], tok[w])
    add("context_" + w, s == 200 and set(b) == {"companies", "corporations", "permissions", "profile", "user_display_name"}, status=s, body=b)

# totals by scope, permission gates and order
s, b, _ = home(tok["checker"], A["corp1"], "all")
add("home_checker_corp1_all", s == 200 and [(t["task_type"], t["count"]) for t in b["tasks"]] == [("LOAD_REQUESTS", 4), ("HR_EXCEPTIONS", 3)] and [o["operation_date"] for o in b["recent_operations"]] == ["2026-12-11", "2026-12-10", "2026-12-09"], status=s, body=b)
s, b, _ = home(tok["maker"], A["corp1"], "all")
add("home_maker_corp1_all_only_company_a", s == 200 and {o["company_code"] for o in b["recent_operations"]} == {A["co_a"]} and [t["count"] for t in b["tasks"]] == [3, 2], status=s, body=b)
s, b, _ = home(tok["limited"], A["corp1"], "all")
add("home_limited_null_fields", s == 200 and b["tasks"] is None and b["recent_operations"] is None, status=s, body=b)
s, b, _ = home(tok["checker"], A["corp2"], A["co_c"])
add("home_checker_company_c_empty", s == 200 and b["tasks"] == [] and b["recent_operations"] == [], status=s, body=b)

# max 3 and same-date order (rows removed right after)
sql(f"INSERT INTO sbx_saly_operations (company_id,label,operation_date,status) SELECT id, 'AUDIT-TIE-'||g, '{A['tie_date']}', 'Pendiente' FROM sbx_saly_companies, generate_series(1,5) g WHERE code='{A['co_c']}' ORDER BY g")
s, b, _ = home(tok["checker"], A["corp2"], "all")
sql("DELETE FROM sbx_saly_operations WHERE label LIKE 'AUDIT-TIE-%'")
add("home_max_three_newest_first_on_tie", s == 200 and [o["label"] for o in b["recent_operations"]] == ["AUDIT-TIE-5", "AUDIT-TIE-4", "AUDIT-TIE-3"], status=s, labels=[o["label"] for o in b["recent_operations"]])


def is_403(s, b):
    return s == 403 and isinstance(b, dict) and set(b) == {"error_code", "trace_code", "correlation_id"} and b["error_code"].endswith("E-FORBIDDEN") and bool(TRACE.match(b["trace_code"]))


for q in A["forbidden_queries"]:
    query = q.get("query")
    if query is None:
        query = q["query_repeat"][0] + q["query_repeat"][1] * q["query_repeat"][2]
    s, b, _ = call(A["home_path"] + ("?" + query if query else ""), tok["maker"])
    add("forbidden_" + q["name"], is_403(s, b), status=s, error_code=b.get("error_code") if isinstance(b, dict) else b)

for q in A["nul_queries"]:
    s, b, _ = call(A["home_path"] + "?" + q["query"], tok["checker"])
    add("invalid_" + q["name"], is_403(s, b), status=s, body_keys=sorted(b) if isinstance(b, dict) else None, error_code=b.get("error_code") if isinstance(b, dict) else b)

# rejections: every reason, on both operations
def rejected(name, token, expected, headers=None):
    for op, path in (("context", A["context_path"]), ("home", f"{A['home_path']}?corporation={A['corp1']}&company=all")):
        s, b, _ = call(path, token, headers=headers)
        add(f"rejected_{name}_{op}", s == 401 and b.get("session_rejected") == expected and set(b) == {"session_rejected", "trace_code", "correlation_id"} and bool(TRACE.match(b["trace_code"])), status=s, session_rejected=b.get("session_rejected"))


rejected("missing", None, "MISSING")
rejected("unknown_token", "no-existe", "INVALID")
rejected("basic_scheme", None, "INVALID", {"Authorization": "Basic eDp5"})
old = tok["maker"]
tok["maker"] = login("maker")
rejected("replaced", old, "REPLACED")
call(A["logout_path"], tok["maker"], method="POST")
rejected("logged_out", tok["maker"], "LOGGED_OUT")
s, _, _ = call(A["context_path"], tok["checker"])
add("logout_of_one_account_keeps_the_other", s == 200, status=s)
t = login("maker")
sql("UPDATE sbx_saly_sessions SET last_seen_at = now() - interval '901 seconds', created_at = created_at - interval '1 hour' WHERE revoked_at IS NULL AND account_id = (SELECT id FROM sbx_saly_accounts WHERE email='" + A["accounts"]["maker"] + "')")
rejected("idle_901s", t, "EXPIRED")

# permissions are read on every request: removing one closes the field at once
sql(f"DELETE FROM sbx_saly_profile_permissions WHERE profile='{A['checker_profile']}' AND permission='history'")
s, b, _ = home(tok["checker"], A["corp1"], "all")
sql(f"INSERT INTO sbx_saly_profile_permissions (profile, permission) VALUES ('{A['checker_profile']}','history')")
add("permission_removed_closes_field", s == 200 and b["recent_operations"] is None and b["tasks"] is not None, status=s)

# read only, CORS and headers
before = sql("SELECT (SELECT count(*) FROM sbx_saly_operations), (SELECT sum(pending_count) FROM sbx_saly_pending_tasks)")
codes = {}
for m in ("POST", "PUT", "DELETE", "PATCH"):
    codes[m] = call(A["home_path"], tok["checker"], method=m, body={})[0]
after = sql("SELECT (SELECT count(*) FROM sbx_saly_operations), (SELECT sum(pending_count) FROM sbx_saly_pending_tasks)")
add("write_methods_rejected", all(c == 405 for c in codes.values()) and before == after, statuses=codes, rows_before=before, rows_after=after)
s, _, h = call(A["home_path"], None, method="OPTIONS", headers={"Origin": A["evil_origin"], "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"})
add("cors_foreign_origin_not_allowed", h.get("Access-Control-Allow-Origin") is None, status=s, allow_origin=h.get("Access-Control-Allow-Origin"))
s, _, h = call(A["context_path"], tok["checker"], headers={"Origin": A["evil_origin"]})
add("response_headers", True, status=s, allow_origin=h.get("Access-Control-Allow-Origin"), cache_control=h.get("Cache-Control"), content_type=h.get("Content-Type"))

lat = []
for _ in range(30):
    t0 = time.perf_counter(); home(tok["checker"], A["corp1"], "all"); lat.append((time.perf_counter() - t0) * 1000)
lat.sort()
add("home_latency_ms", True, median=round(lat[15], 1), max=round(lat[-1], 1), n=30)

json.dump({"base_commit": A["base_commit"], "results": results}, open(sys.argv[2], "w"), ensure_ascii=False, indent=2)
for i, r in enumerate(results):
    print(i, "ok " if r["as_expected"] else "DIFF", r["name"], "" if r["as_expected"] else r["observed"])
