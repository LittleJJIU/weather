-- MySQL 5.7/8.0; run once using the database selected by the operator.
-- Record COLUMN_DEFAULT first for rollback; this does NOT change existing rows.
SELECT COLUMN_DEFAULT FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'role';

ALTER TABLE users ALTER COLUMN role SET DEFAULT 'user';

-- Verification: no password data is selected.
SELECT role, COUNT(*) AS account_count FROM users GROUP BY role;
