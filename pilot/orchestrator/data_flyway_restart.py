#!/usr/bin/env python3
"""CHG-0871: a DATA rollback must survive a real Flyway restart (STD-DB-08).

The psql visibles (data-migration-visible, data-rollback-visible) never start
Flyway, so a U<n> that drops its objects but leaves the version <n> row in
flyway_schema_history passed them: after such a rollback Flyway reports the
schema up to date, does not apply V<n> again and the service fails (req-1095,
audit #1182, U2__sbx_colab_list.sql).

One cycle per rollback U<n>, on the job's disposable database only (the same
guard as the DATA "V2" visibles: pilot or lf_ci, role pilot, over TCP):

1. reset the public schema and start the real service with
   spring.flyway.target=<n>: Flyway applies V1..V<n>;
2. apply U<n> with psql in one transaction; the history must lose exactly
   the version <n> row (DATA_FLYWAY_U_HISTORY_NOT_REVERTED otherwise);
3. start the service again: Flyway must apply V<n> again and leave the same
   relations, constraints and functions as after step 1.

CHG-1149: a product that never migrates when it starts (its deployment runs
Flyway) has no service to restart. When its profile declares the Flyway Maven
goal among the goals that fill the lot's cache (commands.prepare_cache), steps
1 and 3 run that same goal with the target version, as its deployment does;
the rest of the cycle, the guard and the codes are the same.

Modes:
  --undo <path of U<n>>        the lot's visible (data-flyway-restart-visible);
  --all --debt <debt.json>     every U of the rollback directory (CI, job
                               backend); a U listed as known debt with its
                               exact bytes and failure code only warns.

Prints one JSON line; exit 0 on PASS (or known debt only), 1 otherwise.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UNDO = re.compile(r"U([1-9][0-9]*)__[a-z][a-z0-9_]*[.]sql\Z")
HISTORY = "flyway_schema_history"
START_SECONDS = 240
MIGRATE_SECONDS = 240
MIGRATE_GOAL = re.compile(r"org[.]flywaydb:flyway-maven-plugin:[0-9]+(?:[.][0-9]+)*:migrate")
STARTED = re.compile(r"\bStarted \S+ in [0-9.]+ seconds")
DEBT_SCHEMA = "LF_DATA_ROLLBACK_DEBT_V1"
# CHG-0890: V2 adds rule_codes (T7 reads them); V1 files stay valid.
DEBT_SCHEMAS = (DEBT_SCHEMA, "LF_DATA_ROLLBACK_DEBT_V2")
HISTORY_ROWS = (
    "SELECT coalesce(string_agg(version::text || ':' || CASE WHEN success THEN 't' ELSE 'f' END, ',' "
    "ORDER BY installed_rank), '') FROM flyway_schema_history WHERE version IS NOT NULL")
# Same guard as generate_chain.DATA_VISIBLE_GUARD (CHG-0795), restated here so
# this script stays importable without the generator's flat sibling imports;
# test_data_flyway_restart pins that both are identical.
GUARD = (
    "DO $lf_guard$ BEGIN "
    "IF current_database() NOT IN ('pilot','lf_ci') OR current_user <> 'pilot' "
    "OR inet_server_addr() IS NULL THEN "
    "RAISE EXCEPTION 'LF_DATA_VISIBLE_DATABASE_UNTRUSTED'; "
    "END IF; END $lf_guard$")
# Explicit ::text casts: relkind is "char" and text || "char" has no single
# best operator in PostgreSQL (second CI run, DATA_FLYWAY_PSQL_FAILED).
OBJECTS = (
    "SELECT coalesce(string_agg(x, ',' ORDER BY x), '') FROM ("
    "SELECT 'rel:' || c.relname::text || ':' || c.relkind::text AS x FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relname NOT LIKE 'flyway_schema_history%' "
    "UNION ALL SELECT 'con:' || co.conname::text FROM pg_constraint co "
    "JOIN pg_namespace n ON n.oid = co.connamespace "
    "WHERE n.nspname = 'public' AND co.conname NOT LIKE 'flyway_schema_history%' "
    "UNION ALL SELECT 'fn:' || p.proname::text FROM pg_proc p "
    "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public') t")


class Failed(Exception):
    """A cycle verdict: code is the stable reason, detail a short safe text."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def component() -> dict:
    from pilot.config.project_config import area_component
    return area_component("DATA", "maven")


def migrate_goal(item: dict) -> list[str] | None:
    """The product's own Flyway goal, already among those that fill its lot's
    cache; None when its profile declares none, or more than one."""
    found = [argv for argv in item.get("commands", {}).get("prepare_cache", [])
             if MIGRATE_GOAL.fullmatch(argv[-1])]
    return list(found[0]) if len(found) == 1 else None


def psql(*args: str, single: bool = False) -> str:
    argv = ["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", *(["-1"] if single else []), *args]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Failed("DATA_FLYWAY_ENV_DATABASE", "psql did not run") from None
    if done.returncode != 0:
        tail = (done.stderr or "").strip().splitlines()[-1:] or [""]
        raise Failed("DATA_FLYWAY_PSQL_FAILED", tail[0][:300])
    return done.stdout.strip()


def query(sql: str) -> str:
    return psql("-Atqc", sql)


def reset() -> None:
    """Guard first, then an empty public schema (history included)."""
    psql("-c", GUARD, "-c", "DROP SCHEMA IF EXISTS public CASCADE",
         "-c", "CREATE SCHEMA public", single=True)


def history() -> list[tuple[str, str]]:
    """(version, success) of every versioned row, in installed order."""
    if query(f"SELECT to_regclass('{HISTORY}') IS NULL") == "t":
        return []
    # success is boolean: text concatenation would give 'true'/'false', so
    # map it explicitly to the 't'/'f' the cycle compares.
    raw = query(HISTORY_ROWS)
    return [tuple(item.split(":", 1)) for item in raw.split(",") if item]


def objects() -> str:
    return query(OBJECTS)


def package(pom: str) -> Path:
    try:
        done = subprocess.run(["mvn", "-B", "-q", "-f", pom, "-DskipTests", "package"],
                              capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Failed("DATA_FLYWAY_ENV_MAVEN", "mvn did not run") from None
    if done.returncode != 0:
        raise Failed("DATA_FLYWAY_PACKAGE_FAILED", _tail(done.stdout + done.stderr))
    target = (ROOT / pom).parent / "target"
    jars = sorted(p for p in target.glob("*.jar")
                  if not p.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar")))
    if len(jars) != 1:
        raise Failed("DATA_FLYWAY_PACKAGE_FAILED", f"{len(jars)} runnable jars in target/")
    return jars[0]


def _tail(text: str, lines: int = 12) -> str:
    kept = [line.rstrip()[:300] for line in text.splitlines() if line.strip()][-lines:]
    return "\n".join(kept)


def migrate(goal: list[str], version: int) -> str:
    """Apply V1..V<version> with the product's Flyway goal, on the database the
    guard checked (PG* and DB_* come from the same approved values)."""
    if not os.environ.get("DB_URL"):
        raise Failed("DATA_FLYWAY_ENV_DATABASE", "DB_URL is not set")
    location = (ROOT / component()["migrations_root"]).as_posix()
    env = {**os.environ, "FLYWAY_URL": os.environ["DB_URL"],
           "FLYWAY_USER": os.environ.get("DB_USERNAME", ""),
           "FLYWAY_PASSWORD": os.environ.get("DB_PASSWORD", "")}
    argv = [*goal, f"-Dflyway.target={version}", f"-Dflyway.locations=filesystem:{location}"]
    try:
        done = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True,
                              timeout=MIGRATE_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Failed("DATA_FLYWAY_ENV_MAVEN", "mvn did not run") from None
    if done.returncode != 0:
        # Maven explains itself in the last lines; the SQL error comes first.
        why = [line for line in (done.stdout + done.stderr).splitlines()
               if line.startswith("[ERROR]") and line[7:].strip()][:12]
        raise Failed("DATA_FLYWAY_START_FAILED", _tail("\n".join(why)))
    return done.stdout


def runner(item: dict) -> Path | list[str]:
    """What applies the migrations: the packaged service (sandbox, as always)
    or, for a component with its own commands, its Flyway goal."""
    if "commands" not in item:
        return package(item["build_file"])
    goal = migrate_goal(item)
    if goal is None:
        raise Failed("DATA_FLYWAY_NOT_CONFIGURED", "the profile declares no Flyway goal")
    return goal


def start(jar: Path | list[str], version: int) -> str:
    """Start the real service with Flyway up to `version`; stop it once it has
    started. Returns its log. A start that exits or never starts fails."""
    if isinstance(jar, list):
        return migrate(jar, version)
    argv = ["java", "-jar", str(jar), "--server.port=0", f"--spring.flyway.target={version}"]
    try:
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, stdin=subprocess.DEVNULL)
    except OSError:
        raise Failed("DATA_FLYWAY_ENV_JAVA", "java did not run") from None
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.extend(process.stdout), daemon=True)
    reader.start()
    deadline = time.monotonic() + START_SECONDS
    started = False
    while time.monotonic() < deadline:
        if any(STARTED.search(line) for line in list(lines)):
            started = True
            break
        if process.poll() is not None:
            break
        time.sleep(0.5)
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=30)
    reader.join(timeout=10)
    log = "".join(lines)
    if not started:
        raise Failed("DATA_FLYWAY_START_FAILED", _tail(log))
    return log


def cycle(jar: Path | list[str], undo: Path) -> dict:
    match = UNDO.fullmatch(undo.name)
    if match is None or not undo.is_file() or undo.is_symlink():
        raise Failed("DATA_FLYWAY_UNDO_INVALID", undo.as_posix())
    version = int(match.group(1))
    reset()
    start(jar, version)
    before = history()
    if not before or before[-1] != (str(version), "t"):
        raise Failed("DATA_FLYWAY_VERSION_NOT_APPLIED", f"history {before}")
    shape = objects()
    psql("-f", str(undo), single=True)
    after_undo = history()
    if (str(version), "t") in after_undo:
        raise Failed("DATA_FLYWAY_U_HISTORY_NOT_REVERTED",
                     f"{undo.name} leaves version {version} in {HISTORY}: Flyway will not apply it again")
    if after_undo != before[:-1]:
        raise Failed("DATA_FLYWAY_U_HISTORY_CHANGED",
                     f"{undo.name} changes rows of other versions in {HISTORY}")
    try:
        start(jar, version)
    except Failed as exc:
        raise Failed("DATA_FLYWAY_REAPPLY_FAILED", exc.detail) from None
    again = history()
    if not again or again[-1] != (str(version), "t"):
        raise Failed("DATA_FLYWAY_NOT_REAPPLIED", f"history {again}")
    if objects() != shape:
        raise Failed("DATA_FLYWAY_OBJECTS_DIFFER",
                     f"after {undo.name} and a restart the schema differs from V1..V{version}")
    return {"undo": undo.name, "version": version, "status": "PASS"}


def rollback_dir() -> Path:
    item = component()
    declared = item.get("commands", {}).get("rollback_root")
    if declared:
        return ROOT / declared
    return (ROOT / item["migrations_root"]).parent / "rollback"


def load_debt(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text("utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") not in DEBT_SCHEMAS:
        raise Failed("DATA_FLYWAY_DEBT_INVALID", path.as_posix())
    v2 = data["schema_version"] != DEBT_SCHEMA
    entries = {}
    for entry in data.get("entries", []):
        rules = entry.get("rule_codes") if isinstance(entry, dict) else None
        if (not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", "")))
                or not str(entry.get("code", "")).startswith("DATA_FLYWAY_")
                or entry["path"] in entries
                or (v2 and (not isinstance(rules, list) or not rules
                            or any(not isinstance(r, str) or not r for r in rules)
                            or len(set(rules)) != len(rules)))):
            raise Failed("DATA_FLYWAY_DEBT_INVALID", path.as_posix())
        entries[entry["path"]] = entry
    return entries


def run_all(jar: Path | list[str], debt: dict[str, dict]) -> dict:
    results, failed = [], False
    undos = sorted((p for p in rollback_dir().glob("U*.sql") if UNDO.fullmatch(p.name)),
                   key=lambda p: int(UNDO.fullmatch(p.name).group(1)), reverse=True)
    for undo in undos:
        rel = undo.relative_to(ROOT).as_posix()
        entry = debt.get(rel)
        known = entry is not None and hashlib.sha256(undo.read_bytes()).hexdigest() == entry["sha256"]
        try:
            row = cycle(jar, undo)
            if known:
                row["status"] = "DEBT_RESOLVED"   # passes now: remove it from the debt file
        except Failed as exc:
            row = {"undo": undo.name, "code": exc.code, "detail": exc.detail}
            if known and exc.code == entry["code"]:
                row["status"] = "KNOWN_DEBT"
                row["plan"] = entry.get("plan", "")
            else:
                row["status"] = "FAIL"
                failed = True
        results.append(row)
    return {"status": "DATA_FLYWAY_CYCLE_FAIL" if failed else "DATA_FLYWAY_CYCLE_PASS",
            "results": results}


def annotate(result: dict) -> None:
    """GitHub annotations: known debt and resolved debt warn, failures error."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    for row in result.get("results", []):
        if row["status"] == "KNOWN_DEBT":
            print(f"::warning title=STD-DB-08 deuda conocida::{row['undo']}: {row['code']} "
                  f"(no bloquea; {row.get('plan', '')})")
        elif row["status"] == "DEBT_RESOLVED":
            print(f"::warning title=STD-DB-08 deuda resuelta::{row['undo']} ya pasa: quitarlo de la deuda")
        elif row["status"] == "FAIL":
            print(f"::error title=STD-DB-08 rollback::{row['undo']}: {row['code']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--undo")
    mode.add_argument("--all", action="store_true")
    parser.add_argument("--debt")
    args = parser.parse_args(argv)
    try:
        if args.all != bool(args.debt):
            raise Failed("DATA_FLYWAY_ARGUMENTS_INVALID", "--all needs --debt and --undo takes none")
        jar = runner(component())
        if args.all:
            result = run_all(jar, load_debt(ROOT / args.debt))
            annotate(result)
        else:
            undo = (ROOT / args.undo)
            if not undo.resolve().is_relative_to(rollback_dir().resolve()):
                raise Failed("DATA_FLYWAY_UNDO_INVALID", args.undo)
            # The cycle's own "status" must not override the verdict.
            result = {**cycle(jar, undo), "status": "DATA_FLYWAY_RESTART_PASS"}
    except Failed as exc:
        print(json.dumps({"status": "DATA_FLYWAY_RESTART_FAIL", "code": exc.code}, sort_keys=True))
        if exc.detail:
            print(exc.detail, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0 if result["status"] in ("DATA_FLYWAY_RESTART_PASS", "DATA_FLYWAY_CYCLE_PASS") else 1


if __name__ == "__main__":
    sys.exit(main())
