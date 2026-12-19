# Examiner canary, DATA (CHG-0793). Not an exam of any request: it runs
# through publish_exam.py exactly like a real hidden exam (convention v2,
# vendor executor, fixed PATH, empty HOME, disposable database) against the
# project's real Flyway migration and its rollback (the maven component's
# migrations_root in pilot/config and its sibling rollback folder), with psql
# only. It checks what a DATA exam checks: the migration applies, its
# constraints and index exist and hold, a query over the schema answers,
# the rollback removes the objects and the migration applies again.
# Every row is fictitious (example.test addresses, synthetic hashes).
import json
import subprocess
from pathlib import Path


def component(kind):
    """The project's component of this kind, read as data from the workspace."""
    config = Path("pilot/config")
    active = json.loads((config / "active_project.json").read_text("utf-8"))["project_id"]
    project = json.loads((config / "projects" / (active + ".json")).read_text("utf-8"))
    return next(item for item in project["components"].values() if item["kind"] == kind)


MIGRATIONS = Path(component("maven")["migrations_root"])
MIGRATION = MIGRATIONS / "V1__sbx_b2b_login.sql"
ROLLBACK = MIGRATIONS.parent / "rollback" / "U1__sbx_b2b_login.sql"
TABLES = ("sbx_b2b_accounts", "sbx_b2b_login_attempts", "sbx_b2b_sessions")
INDEX = "sbx_b2b_login_attempts_email_normalized_created_at_idx"
MARK = "lf_exam_canary.mark"
# Synthetic bcrypt-shaped value built by SQL: no literal hash in the exam.
HASH = "'$2b$10$' || repeat('a', 53)"


def run(argv):
    # libpq variables come from the Worker's database bridge (PGHOST, PGUSER...).
    try:
        return subprocess.run(["psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", *argv],
                              capture_output=True, text=True, timeout=60)
    except OSError:
        fail("CANARY_ENV_DATABASE psql is not on the fixed PATH")


def query(sql):
    done = run(["-Atqc", sql])
    if done.returncode != 0:
        fail("CANARY_ENV_DATABASE psql failed on an exam query")
    return done.stdout.strip()


def accepted(sql):
    """True when the statement succeeds, False when the database rejects it."""
    return run(["-Atqc", sql]).returncode == 0


def present():
    return [name for name in TABLES if query(f"SELECT to_regclass('{name}') IS NOT NULL") == "t"]


# Each case must start on its own copy of the database (CHG-0742).
if query(f"SELECT to_regclass('{MARK}') IS NULL") != "t":
    fail("CANARY_ENV_DB_NOT_CLEAN a previous case left its rows: no reset between cases")
# CHG-0897: as in the Worker, the hidden exam starts on the database the
# visible commands leave, never on an empty one: after the last visible
# (data-flyway-restart-visible) Flyway has applied V1 with its history.
if query("SELECT to_regclass('flyway_schema_history') IS NOT NULL") != "t":
    fail("CANARY_ENV_DB_NOT_WORKER_STATE the exam does not start where the visible commands end")
# A DATA exam owns its starting point: it resets the schema it checks first.
query("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public")
query(f"CREATE SCHEMA lf_exam_canary; CREATE TABLE {MARK} (id int)")

# CHG-1034: each section is an independent case (lf_case): a failed section
# ends only that case, the exit code is still the first failure and the last
# stderr line lists every failure, as S2 reads it.
# 1. The migration applies and creates its tables.
@lf_case
def case_migration():
    if run(["-f", str(MIGRATION)]).returncode != 0:
        fail("CANARY_DATA_MIGRATION the migration does not apply on a clean database")
    if present() != list(TABLES):
        fail("CANARY_DATA_MIGRATION the migration does not create its tables")


# 2. Constraints hold: a valid account is accepted; a domain in capitals, a
# duplicate by lower(email) and a session of an unknown account are not.
@lf_case
def case_constraints():
    if not accepted("INSERT INTO sbx_b2b_accounts (email, password_hash, company_code, profile) "
                    f"VALUES ('ana@example.test', {HASH}, 'EMP-01', 'SBX_B2B_OPERADOR')"):
        fail("CANARY_DATA_CONSTRAINT a valid account is rejected")
    if accepted("INSERT INTO sbx_b2b_accounts (email, password_hash, company_code, profile) "
                f"VALUES ('luis@EXAMPLE.test', {HASH}, 'EMP-01', 'SBX_B2B_OPERADOR')"):
        fail("CANARY_DATA_CONSTRAINT an e-mail with a domain in capitals is accepted")
    if accepted("INSERT INTO sbx_b2b_accounts (email, password_hash, company_code, profile) "
                f"VALUES ('ANA@example.test', {HASH}, 'EMP-01', 'SBX_B2B_OPERADOR')"):
        fail("CANARY_DATA_CONSTRAINT a duplicate e-mail (case-insensitive) is accepted")
    if accepted("INSERT INTO sbx_b2b_sessions (account_id, token_hash, expires_at) "
                "VALUES (999999, repeat('0', 64), now() + interval '1 hour')"):
        fail("CANARY_DATA_CONSTRAINT a session of an unknown account is accepted")


# 3. The lookup index of the attempts exists.
@lf_case
def case_index():
    if query(f"SELECT count(*) FROM pg_indexes WHERE indexname = '{INDEX}'") != "1":
        fail("CANARY_DATA_INDEX the attempts lookup index is missing")


# 4. A query over the schema answers: the account's open session.
@lf_case
def case_query():
    if not accepted("INSERT INTO sbx_b2b_sessions (account_id, token_hash, expires_at) "
                    "SELECT id, repeat('0', 64), now() + interval '1 hour' FROM sbx_b2b_accounts "
                    "WHERE email = 'ana@example.test'"):
        fail("CANARY_DATA_QUERY a session of an existing account is rejected")
    if query("SELECT count(*) FROM sbx_b2b_sessions s JOIN sbx_b2b_accounts a ON a.id = s.account_id "
             "WHERE a.email = 'ana@example.test' AND s.revoked_at IS NULL") != "1":
        fail("CANARY_DATA_QUERY the open session of the account is not found")


# 5. The rollback applies and removes this migration's objects and, with
# Flyway's history present (here a minimal stand-in, CHG-0871, STD-DB-08),
# only its own version's row, so Flyway applies the migration again.
@lf_case
def case_rollback():
    query("CREATE TABLE flyway_schema_history (version varchar(50), success boolean); "
          "INSERT INTO flyway_schema_history VALUES ('0', true), ('1', true)")
    if run(["-f", str(ROLLBACK)]).returncode != 0:
        fail("CANARY_DATA_ROLLBACK the rollback does not apply")
    if present():
        fail("CANARY_DATA_ROLLBACK the rollback leaves tables of the migration")
    if query("SELECT to_regprocedure('sbx_b2b_touch_updated_at()') IS NULL") != "t":
        fail("CANARY_DATA_ROLLBACK the rollback leaves the migration's function")
    if query("SELECT string_agg(version, ',' ORDER BY version) FROM flyway_schema_history") != "0":
        fail("CANARY_DATA_ROLLBACK_HISTORY the rollback does not remove only its own version from Flyway's history")
    query("DROP TABLE flyway_schema_history")


# 6. After the rollback, the migration applies again.
@lf_case
def case_reapply():
    if run(["-f", str(MIGRATION)]).returncode != 0 or present() != list(TABLES):
        fail("CANARY_DATA_REAPPLY the migration does not apply again after its rollback")


print("CANARY_DATA_PASS")
