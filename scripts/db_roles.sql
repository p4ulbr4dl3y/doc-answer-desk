-- Bootstrap/migrate the database boundary (sec3, ADR-0074 §8).
-- Run as the Postgres bootstrap superuser, after sourcing .env into the shell so the
-- OCRAG_*_PASSWORD variables are present:
--   set -a; . ./.env; set +a
--   docker compose exec -T -e OCRAG_ADMIN_PASSWORD -e OCRAG_STORE_PASSWORD \
--     -e OCRAG_STATE_PASSWORD -e OCRAG_KEYS_PASSWORD -e OCRAG_AUDIT_PASSWORD db \
--     psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 < scripts/db_roles.sql
--
-- Role names and schema names are fixed; passwords arrive through the environment, never
-- in this file. The schemas are owned by ocrrag_admin (so it can restore them); application
-- roles may create objects only in their own schema. key_audit lives in audit and is
-- append-only to application roles.

\set ON_ERROR_STOP on
\getenv admin_password OCRAG_ADMIN_PASSWORD
\getenv store_password OCRAG_STORE_PASSWORD
\getenv state_password OCRAG_STATE_PASSWORD
\getenv keys_password OCRAG_KEYS_PASSWORD
\getenv audit_password OCRAG_AUDIT_PASSWORD

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'ocrrag_admin', :'admin_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_admin');
\gexec
ALTER ROLE ocrrag_admin WITH LOGIN CREATEDB CREATEROLE BYPASSRLS PASSWORD :'admin_password';

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'ocrrag_store', :'store_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_store');
\gexec
ALTER ROLE ocrrag_store WITH LOGIN PASSWORD :'store_password';

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'ocrrag_state', :'state_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_state');
\gexec
ALTER ROLE ocrrag_state WITH LOGIN PASSWORD :'state_password';

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'ocrrag_keys', :'keys_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_keys');
\gexec
ALTER ROLE ocrrag_keys WITH LOGIN PASSWORD :'keys_password';

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'ocrrag_audit', :'audit_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ocrrag_audit');
\gexec
ALTER ROLE ocrrag_audit WITH LOGIN PASSWORD :'audit_password';

GRANT ocrrag_store, ocrrag_state, ocrrag_keys, ocrrag_audit TO ocrrag_admin;

SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', current_database())
\gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO ocrrag_admin, ocrrag_store, ocrrag_state, ocrrag_keys, ocrrag_audit', current_database())
\gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ocrrag_store, ocrrag_state, ocrrag_keys, ocrrag_audit, ocrrag_admin;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE SCHEMA IF NOT EXISTS store AUTHORIZATION ocrrag_admin;
CREATE SCHEMA IF NOT EXISTS state AUTHORIZATION ocrrag_admin;
CREATE SCHEMA IF NOT EXISTS keys AUTHORIZATION ocrrag_admin;
CREATE SCHEMA IF NOT EXISTS audit AUTHORIZATION ocrrag_admin;
ALTER SCHEMA store OWNER TO ocrrag_admin;
ALTER SCHEMA state OWNER TO ocrrag_admin;
ALTER SCHEMA keys OWNER TO ocrrag_admin;
ALTER SCHEMA audit OWNER TO ocrrag_admin;
GRANT USAGE, CREATE ON SCHEMA store TO ocrrag_store;
GRANT USAGE, CREATE ON SCHEMA state TO ocrrag_state;
GRANT USAGE, CREATE ON SCHEMA keys TO ocrrag_keys;
GRANT USAGE ON SCHEMA audit TO ocrrag_keys, ocrrag_audit;

-- Move the default single-schema installation in-place. Indexes and owned serial
-- sequences follow their table. A conflicting relation is an operator error, not a reason
-- to silently leave a half-migrated database.
DO $migration$
DECLARE
  item record;
  public_name text;
  target_name text;
BEGIN
  FOR item IN
    SELECT * FROM (VALUES
      ('store', 'ocrrag_store', 'chunks'),
      ('store', 'ocrrag_store', 'chunks_documents'),
      ('store', 'ocrrag_store', 'chunks_pages'),
      ('store', 'ocrrag_store', 'chunks_blocks'),
      ('store', 'ocrrag_store', 'chunks_tables'),
      ('store', 'ocrrag_store', 'chunks_cells'),
      ('state', 'ocrrag_state', 'sessions'),
      ('state', 'ocrrag_state', 'session_events'),
      ('state', 'ocrrag_state', 'session_feedback'),
      ('state', 'ocrrag_state', 'error_reports'),
      ('state', 'ocrrag_state', 'quality_tickets'),
      ('state', 'ocrrag_state', 'jobs'),
      ('state', 'ocrrag_state', 'blobs'),
      ('keys', 'ocrrag_keys', 'keys'),
      ('audit', 'ocrrag_admin', 'key_audit')
    ) AS relations(schema_name, owner_name, relation_name)
  LOOP
    public_name := format('%I.%I', 'public', item.relation_name);
    target_name := format('%I.%I', item.schema_name, item.relation_name);
    IF to_regclass(public_name) IS NOT NULL THEN
      IF to_regclass(target_name) IS NOT NULL THEN
        RAISE EXCEPTION 'both % and % exist; reconcile them before running db_roles.sql',
          public_name, target_name;
      END IF;
      EXECUTE format('ALTER TABLE %s SET SCHEMA %I', public_name, item.schema_name);
    END IF;
    IF to_regclass(target_name) IS NOT NULL THEN
      EXECUTE format('ALTER TABLE %s OWNER TO %I', target_name, item.owner_name);
    END IF;
  END LOOP;
END
$migration$;

-- The append-only key audit table is provisioned by the operator. The keys process may
-- select and append rows, but cannot update/delete them or create objects in audit.
CREATE TABLE IF NOT EXISTS audit.key_audit (
  id      bigserial PRIMARY KEY,
  at      timestamptz NOT NULL,
  actor   text NOT NULL,
  action  text NOT NULL,
  key_id  text NOT NULL,
  name    text NOT NULL,
  detail  text NOT NULL DEFAULT ''
);
ALTER TABLE audit.key_audit OWNER TO ocrrag_admin;
GRANT SELECT, INSERT ON audit.key_audit TO ocrrag_keys;
GRANT INSERT ON audit.key_audit TO ocrrag_audit;
GRANT USAGE, SELECT ON SEQUENCE audit.key_audit_id_seq TO ocrrag_keys, ocrrag_audit;

-- The operations journal (F-13, ADR-0074 §8): one row per operation, identifiers and
-- volumes, never document content. Provisioned by the operator like `key_audit`;
-- append-only for every application role. The API reads it through `ocrrag_keys` and
-- writes it through `ocrrag_audit`; no application role updates or deletes rows.
CREATE TABLE IF NOT EXISTS audit.operations (
  id          bigserial PRIMARY KEY,
  request_id  text NOT NULL,
  at          timestamptz NOT NULL,
  subject     text NOT NULL,
  key_id      text,
  scope       text NOT NULL,
  action      text NOT NULL,
  resource    text NOT NULL DEFAULT '',
  result      text NOT NULL DEFAULT 'ok',
  bytes       bigint NOT NULL DEFAULT 0,
  status      integer NOT NULL DEFAULT 200
);
ALTER TABLE audit.operations OWNER TO ocrrag_admin;
GRANT SELECT, INSERT ON audit.operations TO ocrrag_audit;
GRANT SELECT ON audit.operations TO ocrrag_keys;
GRANT USAGE, SELECT ON SEQUENCE audit.operations_id_seq TO ocrrag_keys, ocrrag_audit;

-- App roles only see their own data domain. The admin role inherits the application
-- grants for pg_dump; owning the schemas lets it restore/drop them without making it a
-- superuser. Future tables get the same maintenance access.
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA store TO ocrrag_store, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA store TO ocrrag_store, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA state TO ocrrag_state, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA state TO ocrrag_state, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA keys TO ocrrag_keys, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA keys TO ocrrag_keys, ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA audit TO ocrrag_admin;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA audit TO ocrrag_admin;

ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_store IN SCHEMA store
  GRANT ALL PRIVILEGES ON TABLES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_store IN SCHEMA store
  GRANT ALL PRIVILEGES ON SEQUENCES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_state IN SCHEMA state
  GRANT ALL PRIVILEGES ON TABLES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_state IN SCHEMA state
  GRANT ALL PRIVILEGES ON SEQUENCES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_keys IN SCHEMA keys
  GRANT ALL PRIVILEGES ON TABLES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_keys IN SCHEMA keys
  GRANT ALL PRIVILEGES ON SEQUENCES TO ocrrag_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_admin IN SCHEMA audit
  GRANT INSERT ON TABLES TO ocrrag_audit;
ALTER DEFAULT PRIVILEGES FOR ROLE ocrrag_admin IN SCHEMA audit
  GRANT USAGE, SELECT ON SEQUENCES TO ocrrag_audit;

ALTER ROLE ocrrag_store SET search_path = store, public;
ALTER ROLE ocrrag_state SET search_path = state, public;
ALTER ROLE ocrrag_keys SET search_path = keys, public;
ALTER ROLE ocrrag_audit SET search_path = audit, public;
ALTER ROLE ocrrag_admin SET search_path = store, state, keys, audit, public;
