# Quarkus canary, DATA (CHG-1117). Not an exam of any request: it runs
# through publish_exam.py like a real hidden exam (convention v2, vendor
# executor, fixed PATH, empty HOME, disposable database) on a clone of the
# product repository (pilot/orchestrator/fixtures/quarkus_canary/source.json).
# The migration is applied as the deploy applies it, with Flyway 11 (here its
# Maven plugin, pinned), never by the app at start; the rollback U1 with psql.
import os
import subprocess

POM = "core/pom.xml"
SETTINGS = ".github/maven/settings.xml"
FLYWAY = "org.flywaydb:flyway-maven-plugin:11.20.3"
MIGRATIONS = "core/src/main/resources/db/migration"
ROLLBACK = "core/src/main/resources/db/rollback/U1__init.sql"


def psql(*args):
    # libpq variables come from the Worker's database bridge (PGHOST, PGUSER...).
    try:
        return subprocess.run(["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", *args],
                              capture_output=True, text=True, timeout=60)
    except OSError:
        fail("CANARY_Q_ENV_DATABASE psql is not on the fixed PATH")


def query(sql):
    done = psql("-Atqc", sql)
    if done.returncode != 0:
        fail("CANARY_Q_ENV_DATABASE psql failed on an exam query")
    return done.stdout.strip()


def flyway(goal):
    """Flyway 11 against the Worker's disposable database (DB_URL is JDBC)."""
    env = {**os.environ, "FLYWAY_URL": os.environ.get("DB_URL", ""),
           "FLYWAY_USER": os.environ.get("DB_USERNAME", ""),
           "FLYWAY_PASSWORD": os.environ.get("DB_PASSWORD", ""),
           "FLYWAY_LOCATIONS": "filesystem:" + MIGRATIONS}
    if not env["FLYWAY_URL"]:
        fail("CANARY_Q_ENV_DATABASE the Worker bridge gave no DB_URL")
    try:
        return subprocess.run(["mvn", "-B", "-q", "-s", SETTINGS, "-f", POM, FLYWAY + ":" + goal],
                              capture_output=True, text=True, timeout=420, env=env)
    except OSError:
        fail("CANARY_Q_ENV_MAVEN mvn is not on the fixed PATH")


def applied():
    """Rows of deploy_probe and V1's successful rows in Flyway's history."""
    table = query("SELECT to_regclass('deploy_probe') IS NOT NULL") == "t"
    rows = query("SELECT count(*) FROM deploy_probe") if table else "absent"
    history = query("SELECT count(*) FROM flyway_schema_history WHERE version = '1' AND success") \
        if query("SELECT to_regclass('flyway_schema_history') IS NOT NULL") == "t" else "absent"
    return rows, history


# A DATA exam owns its starting point: the schema it checks starts empty.
query("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public")

# 1. V1 applies with Flyway and creates its technical table with its row.
if flyway("migrate").returncode != 0:
    fail("CANARY_Q_ENV_FLYWAY flyway migrate failed on a clean database")
if applied() != ("1", "1"):
    fail("CANARY_Q_DATA_MIGRATION V1 does not leave deploy_probe with its row and V1 in the history")

# 2. U1 reverts it: no table, and no V1 row left in Flyway's history.
if psql("-f", ROLLBACK).returncode != 0:
    fail("CANARY_Q_DATA_ROLLBACK the rollback U1 does not apply")
if query("SELECT to_regclass('deploy_probe') IS NULL") != "t":
    fail("CANARY_Q_DATA_ROLLBACK the rollback U1 leaves deploy_probe")
if query("SELECT count(*) FROM flyway_schema_history WHERE version = '1'") != "0":
    fail("CANARY_Q_DATA_ROLLBACK the rollback U1 leaves V1 in Flyway's history")

# 3. V1 applies again and Flyway validates.
if flyway("migrate").returncode != 0:
    fail("CANARY_Q_DATA_REAPPLY flyway migrate fails after the rollback")
if applied() != ("1", "1"):
    fail("CANARY_Q_DATA_REAPPLY V1 is not applied again after the rollback")
if flyway("validate").returncode != 0:
    fail("CANARY_Q_DATA_REAPPLY flyway validate fails after applying V1 again")
print("CANARY_QUARKUS_DATA_PASS")
