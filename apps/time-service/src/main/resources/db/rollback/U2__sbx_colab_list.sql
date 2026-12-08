-- Remove only V2 objects and the added FK; preserve all V1 accounts and data.
DROP TABLE sbx_collaborators;
ALTER TABLE sbx_b2b_accounts DROP CONSTRAINT sbx_b2b_accounts_company_code_fkey;
DROP TABLE sbx_companies;

-- Forget only V2 so Flyway can reapply it on the next startup.
DO $lf_flyway$ BEGIN
    IF to_regclass('flyway_schema_history') IS NOT NULL THEN
        DELETE FROM flyway_schema_history WHERE version = '2';
    END IF;
END $lf_flyway$;
