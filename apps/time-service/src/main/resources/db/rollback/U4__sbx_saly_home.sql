-- Undo only V4, in reverse dependency order. Preserve all V1-V3 objects.
DROP TABLE IF EXISTS sbx_saly_operations;
DROP TABLE IF EXISTS sbx_saly_pending_tasks;
DROP TABLE IF EXISTS sbx_saly_profile_permissions;
DROP TABLE IF EXISTS sbx_saly_account_companies;
DROP TABLE IF EXISTS sbx_saly_companies;
DROP TABLE IF EXISTS sbx_saly_corporations;

DO $lf_flyway$ BEGIN
    IF to_regclass('flyway_schema_history') IS NOT NULL THEN
        DELETE FROM flyway_schema_history WHERE version = '4';
    END IF;
END $lf_flyway$;
