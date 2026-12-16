#!/bin/sh
# Database roles (NFR4). Run once by the postgres image on first start (empty volume), as
# the bootstrap superuser, before 20-grants.sql.
#
#   weather_migrator  owns the database (and so the public schema); runs Alembic.
#   weather_app       the API at runtime: connect only; table rights come from 20-grants.sql.
#
# Passwords are read inside psql with \getenv, so they never appear on a command line
# (ps, /proc), and reach SQL only as psql variables (:'name' is quoted as a literal), so a
# password can't inject SQL. Nothing here is logged.
set -eu

: "${POSTGRES_MIGRATOR_PASSWORD:?required (see .env.example)}"
: "${POSTGRES_APP_PASSWORD:?required (see .env.example)}"

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv db POSTGRES_DB
\getenv migrator_password POSTGRES_MIGRATOR_PASSWORD
\getenv app_password POSTGRES_APP_PASSWORD

CREATE ROLE weather_migrator LOGIN PASSWORD :'migrator_password';
-- Each API instance opens at most pool + overflow connections (<= 40 by config bounds;
-- 10 at the defaults), so 100 allows several instances and rolling restarts.
CREATE ROLE weather_app LOGIN PASSWORD :'app_password' CONNECTION LIMIT 100;

-- On PostgreSQL 15+ the public schema is owned by the database owner, so this makes the
-- migrator the only role (besides the superuser) that can create objects in it.
ALTER DATABASE :"db" OWNER TO weather_migrator;

REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO weather_app;
SQL
