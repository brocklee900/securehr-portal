-- Lets HR admins move an employee to another department. Run after 08_hr_title_change.sql. Safe to re-run.
--
-- Department membership is a history like titles and salaries (dept_emp: from_date, to_date '9999-01-01' while
-- current). A transfer inserts the new membership (effective date -> '9999-01-01') and closes the current one, in one
-- transaction, with the same protections as 05 and 08: UPDATE on to_date only, only with hr_admin and only on the open
-- row, and a trigger for the date, pending and own-record rules. Two things are specific to departments:
--   * A current department manager cannot be moved (they would keep managing, and seeing the salaries of, the old
--     department while working in the new one). Enforced here and in the API.
--   * Who counts as a manager's staff now means "in that department today", not "membership ending 9999-01-01". A
--     scheduled transfer closes the old row early, so the old rule would hand the salary to the new manager before the
--     move. The manager salary policy below is rewritten accordingly (same results for everyone else).
SET search_path TO hr, public;

-- 1. Returning to a former department needs a second row for the same (employee, department), which the migrated
--    primary key (emp_no, dept_no) forbids. Widen it to include from_date. Done once; skipped when already widened.
DO $$
DECLARE pk text; def text;
BEGIN
  SELECT conname, pg_get_constraintdef(oid) INTO pk, def FROM pg_constraint
  WHERE conrelid = 'hr.dept_emp'::regclass AND contype = 'p';
  IF pk IS NOT NULL AND def NOT LIKE '%from_date%' THEN
    EXECUTE format('ALTER TABLE hr.dept_emp DROP CONSTRAINT %I', pk);
    ALTER TABLE hr.dept_emp ADD CONSTRAINT dept_emp_pkey PRIMARY KEY (emp_no, dept_no, from_date);
  END IF;
END $$;

-- 2. At most one current department per employee (checked at COMMIT: a transfer briefly has two open rows).
DO $$
DECLARE offenders text;
BEGIN
  SELECT string_agg(emp_no::text, ', ') INTO offenders FROM (
    SELECT emp_no FROM hr.dept_emp WHERE to_date = '9999-01-01' GROUP BY emp_no HAVING count(*) > 1 LIMIT 20) s;
  IF offenders IS NOT NULL THEN
    RAISE EXCEPTION 'These employees already have more than one current department, fix them first: %', offenders;
  END IF;
END $$;
ALTER TABLE hr.dept_emp DROP CONSTRAINT IF EXISTS dept_emp_one_current;
ALTER TABLE hr.dept_emp ADD CONSTRAINT dept_emp_one_current
  EXCLUDE USING btree (emp_no WITH =) WHERE (to_date = '9999-01-01') DEFERRABLE INITIALLY DEFERRED;

-- 3. The only change the app may make to a membership: end the current one.
REVOKE UPDATE ON hr.dept_emp FROM portal_app;
GRANT UPDATE (to_date) ON hr.dept_emp TO portal_app;

DROP POLICY IF EXISTS dept_emp_close_hr ON hr.dept_emp;
CREATE POLICY dept_emp_close_hr ON hr.dept_emp FOR UPDATE TO portal_app
  USING (app.current_role() = 'hr_admin' AND to_date = '9999-01-01')
  WITH CHECK (app.current_role() = 'hr_admin');

CREATE OR REPLACE FUNCTION app.dept_emp_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_user <> 'portal_app' OR app.current_role() <> 'hr_admin' THEN
    RETURN NEW;   -- other roles: row-level security refuses them with "permission denied"
  END IF;

  IF NEW.emp_no = app.current_emp_no() THEN
    RAISE EXCEPTION 'You cannot change your own department' USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF TG_OP = 'INSERT' THEN
    -- A new hire's first department may start on any hire date; anyone else only moves from today on.
    IF EXISTS (SELECT 1 FROM hr.dept_emp WHERE emp_no = NEW.emp_no)
       AND (NEW.from_date < current_date OR NEW.to_date <> '9999-01-01') THEN
      RAISE EXCEPTION 'A transfer must take effect today or later and become the current department'
        USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;

  IF NEW.emp_no IS DISTINCT FROM OLD.emp_no OR NEW.dept_no IS DISTINCT FROM OLD.dept_no
     OR NEW.from_date IS DISTINCT FROM OLD.from_date THEN
    RAISE EXCEPTION 'Only the end date of a department membership can change' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.to_date <> '9999-01-01' THEN
    RAISE EXCEPTION 'Only the current department membership can be closed' USING ERRCODE = 'check_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM hr.dept_manager WHERE emp_no = NEW.emp_no AND to_date > current_date) THEN
    RAISE EXCEPTION 'This employee manages a department; change that department''s manager before moving them'
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.from_date > current_date THEN
    RAISE EXCEPTION 'This employee already has a pending transfer (from %)', OLD.from_date
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.to_date < current_date OR NEW.to_date <= OLD.from_date THEN
    RAISE EXCEPTION 'A transfer must take effect today or later, after the current membership started'
      USING ERRCODE = 'check_violation';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM hr.dept_emp
                 WHERE emp_no = NEW.emp_no AND from_date = NEW.to_date AND to_date = '9999-01-01')
     AND NOT app.is_departure(NEW.emp_no, NEW.to_date) THEN   -- offboarding: see 05 and 10
    RAISE EXCEPTION 'Add the new department membership (starting %) before closing the current one', NEW.to_date
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS dept_emp_guard ON hr.dept_emp;
CREATE TRIGGER dept_emp_guard BEFORE INSERT OR UPDATE ON hr.dept_emp
  FOR EACH ROW EXECUTE FUNCTION app.dept_emp_guard();

-- 4. Managers see the salaries of people in their department *today*, managing it *today* (replaces the policy from
--    02_post_migration.sql, which read "ends 9999-01-01" for both).
DROP POLICY IF EXISTS salaries_mgr ON hr.salaries;
CREATE POLICY salaries_mgr ON hr.salaries FOR SELECT TO portal_app
  USING (
    app.current_role() = 'manager' AND emp_no IN (
      SELECT de.emp_no FROM hr.dept_emp de
      WHERE de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE AND de.dept_no IN (
        SELECT dm.dept_no FROM hr.dept_manager dm
        WHERE dm.emp_no = app.current_emp_no() AND dm.from_date <= CURRENT_DATE AND dm.to_date > CURRENT_DATE))
  );
