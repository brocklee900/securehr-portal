-- Idempotency keys for creating employees, so a repeated "Create employee" (double click, network retry) cannot hire
-- the same person twice. Run after 10_hr_offboarding.sql. Safe to re-run.
--
-- The API stores one row per (HR admin, endpoint, key) in the same transaction as the hire, so a key exists only if
-- that hire committed. A repeat with the same key and the same details gets the first result back; the same key with
-- different details is refused. Two simultaneous requests with one key: the primary key makes the second wait for
-- the first and then fail, which rolls back its hire, and the API answers it with the first result.
-- No personal data: only a hash of the request and the employee number it produced (the replayed answer is rebuilt
-- from the request, which is identical by definition). Each HR admin sees only their own keys.
SET search_path TO app, public;

CREATE OR REPLACE FUNCTION app.current_username() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT COALESCE(current_setting('app.username', true), '') $$;
GRANT EXECUTE ON FUNCTION app.current_username() TO portal_app;

CREATE TABLE IF NOT EXISTS app.idempotency_keys (
  username     text NOT NULL,
  endpoint     text NOT NULL,
  key          text NOT NULL CHECK (key ~ '^[A-Za-z0-9_-]{8,100}$'),
  request_hash text NOT NULL,
  emp_no       int  NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT idempotency_keys_pkey PRIMARY KEY (username, endpoint, key)
);

GRANT SELECT, INSERT ON app.idempotency_keys TO portal_app;   -- no UPDATE or DELETE: a key cannot be repointed
ALTER TABLE app.idempotency_keys ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS idempotency_own_read ON app.idempotency_keys;
DROP POLICY IF EXISTS idempotency_own_insert ON app.idempotency_keys;
CREATE POLICY idempotency_own_read ON app.idempotency_keys FOR SELECT TO portal_app
  USING (username = app.current_username() AND username <> '');
CREATE POLICY idempotency_own_insert ON app.idempotency_keys FOR INSERT TO portal_app
  WITH CHECK (username = app.current_username() AND username <> '' AND app.current_role() = 'hr_admin');
