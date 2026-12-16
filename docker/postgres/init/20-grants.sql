-- Privileges of the API's runtime role (NFR4). Applied by the postgres image on first
-- start, after 10-roles.sh; also loaded verbatim by tests/integration/test_db_roles.py.
--
-- weather_migrator owns the schema objects (it runs Alembic); weather_app may only read
-- and write rows: no DDL, no DELETE, no TRUNCATE. No secrets in this file.

-- Nobody but the owner creates objects in the schema (the PostgreSQL 15+ default, stated
-- explicitly so the intent doesn't depend on the server version).
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO weather_app;

-- Tables and sequences that already exist (none on a fresh database; all on a re-run).
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO weather_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO weather_app;

-- Tables and sequences the migrator creates later get the same rights automatically.
ALTER DEFAULT PRIVILEGES FOR ROLE weather_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE ON TABLES TO weather_app;
ALTER DEFAULT PRIVILEGES FOR ROLE weather_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO weather_app;
