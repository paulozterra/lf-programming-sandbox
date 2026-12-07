-- Reverse only this migration's objects, in foreign-key dependency order.
-- Never cascade into unrelated objects or drop pre-existing application tables.
DROP TABLE IF EXISTS sbx_b2b_sessions;
DROP TABLE IF EXISTS sbx_b2b_login_attempts;
DROP TABLE IF EXISTS sbx_b2b_accounts;
DROP FUNCTION IF EXISTS sbx_b2b_touch_updated_at();
-- STD-DB-08 (CHG-0871): remove only this version from Flyway's history, if present,
-- so Flyway applies V1 again on the next start.
DO $lf_flyway$ BEGIN
  IF to_regclass('flyway_schema_history') IS NOT NULL THEN
    DELETE FROM flyway_schema_history WHERE version = '1';
  END IF;
END $lf_flyway$;
