#!/bin/sh
# Runs once, when the Postgres volume is first initialised (audit V18).
# POSTGRES_USER (superuser) owns the schema and is used only for migrations.
# The API and worker connect as veriq_app: data access only, no DDL, no superuser,
# and no UPDATE/DELETE on audit_events (revoked by migration a1b2c3d4e5f6).
set -eu
: "${POSTGRES_APP_PASSWORD:?set POSTGRES_APP_PASSWORD}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_pw="$POSTGRES_APP_PASSWORD" <<'SQL'
CREATE ROLE veriq_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_pw';
GRANT CONNECT ON DATABASE :"DBNAME" TO veriq_app;
GRANT USAGE ON SCHEMA public TO veriq_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- Tables and sequences created later by the migration role:
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO veriq_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO veriq_app;
SQL
