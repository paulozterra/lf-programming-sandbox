-- Remove only V2 objects and the added FK; preserve all V1 accounts and data.
DROP TABLE sbx_collaborators;
ALTER TABLE sbx_b2b_accounts DROP CONSTRAINT sbx_b2b_accounts_company_code_fkey;
DROP TABLE sbx_companies;
