-- Lets HR admins change an employee's job title (promotions). Run after 05_hr_salary_adjust.sql. Safe to re-run.
--
-- Titles are a history like salaries: one row per title, with from_date and to_date ('9999-01-01' while current).
-- A change inserts the new title (effective date -> '9999-01-01') and closes the current row (its to_date becomes the
-- effective date), in one transaction. This mirrors 05 exactly:
--   * column privilege: only titles.to_date can be updated, so a title or start date can never be edited;
--   * row-level security: only with hr_admin, and only on the row that is still open;
--   * a trigger: the new end date must be today or later, after the old row started, and equal the start of an
--     already-inserted replacement; no second pending change; no change to one's own title.
-- "Not another HR admin's title" needs LDAP and is enforced by the API, as for salaries.
-- The directory reads a person's title as the one in effect today (from_date <= today < to_date), so a scheduled
-- promotion only shows from its start date.
SET search_path TO hr, public;

DO $$
DECLARE offenders text;
BEGIN
  SELECT string_agg(emp_no::text, ', ') INTO offenders FROM (
    SELECT emp_no FROM hr.titles WHERE to_date = '9999-01-01' GROUP BY emp_no HAVING count(*) > 1 LIMIT 20) s;
  IF offenders IS NOT NULL THEN
    RAISE EXCEPTION 'These employees already have more than one current title, fix them first: %', offenders;
  END IF;
END $$;
ALTER TABLE hr.titles DROP CONSTRAINT IF EXISTS titles_one_current;
ALTER TABLE hr.titles ADD CONSTRAINT titles_one_current
  EXCLUDE USING btree (emp_no WITH =) WHERE (to_date = '9999-01-01') DEFERRABLE INITIALLY DEFERRED;

REVOKE UPDATE ON hr.titles FROM portal_app;
GRANT UPDATE (to_date) ON hr.titles TO portal_app;

DROP POLICY IF EXISTS titles_close_hr ON hr.titles;
CREATE POLICY titles_close_hr ON hr.titles FOR UPDATE TO portal_app
  USING (app.current_role() = 'hr_admin' AND to_date = '9999-01-01')
  WITH CHECK (app.current_role() = 'hr_admin');

CREATE OR REPLACE FUNCTION app.titles_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_user <> 'portal_app' OR app.current_role() <> 'hr_admin' THEN
    RETURN NEW;   -- other roles: row-level security refuses them with "permission denied"
  END IF;

  IF NEW.emp_no = app.current_emp_no() THEN
    RAISE EXCEPTION 'You cannot change your own title' USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF TG_OP = 'INSERT' THEN
    -- A new hire's first title may start on any hire date; anyone else only gets a new current title from today on.
    IF EXISTS (SELECT 1 FROM hr.titles WHERE emp_no = NEW.emp_no)
       AND (NEW.from_date < current_date OR NEW.to_date IS DISTINCT FROM DATE '9999-01-01') THEN
      RAISE EXCEPTION 'A title change must take effect today or later and become the current title'
        USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;

  IF NEW.emp_no IS DISTINCT FROM OLD.emp_no OR NEW.title IS DISTINCT FROM OLD.title
     OR NEW.from_date IS DISTINCT FROM OLD.from_date THEN
    RAISE EXCEPTION 'Only the end date of a title can change' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.to_date IS DISTINCT FROM DATE '9999-01-01' THEN
    RAISE EXCEPTION 'Only the current title can be closed' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.from_date > current_date THEN
    RAISE EXCEPTION 'This employee already has a pending title change (from %)', OLD.from_date
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.to_date IS NULL OR NEW.to_date < current_date OR NEW.to_date <= OLD.from_date THEN
    RAISE EXCEPTION 'A title change must take effect today or later, after the current title started'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM hr.titles
                 WHERE emp_no = NEW.emp_no AND from_date = NEW.to_date AND to_date = '9999-01-01')
     AND NOT app.is_departure(NEW.emp_no, NEW.to_date) THEN   -- offboarding: see 05 and 10
    RAISE EXCEPTION 'Add the new title (starting %) before closing the current one', NEW.to_date
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS titles_guard ON hr.titles;
CREATE TRIGGER titles_guard BEFORE INSERT OR UPDATE ON hr.titles
  FOR EACH ROW EXECUTE FUNCTION app.titles_guard();
