-- Undo only V3, in reverse dependency order. Preserve all V1/V2 objects.
DROP TABLE IF EXISTS sbx_saly_sessions;
DROP TABLE IF EXISTS sbx_saly_login_attempts;
DROP TABLE IF EXISTS sbx_saly_accounts;

DO $lf_flyway$ BEGIN
    IF to_regclass('flyway_schema_history') IS NOT NULL THEN
        DELETE FROM flyway_schema_history WHERE version = '3';
    END IF;
END $lf_flyway$;
