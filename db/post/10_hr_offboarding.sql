-- Offboarding: HR records that an employee leaves on a date, and their current department, title and salary end on
-- that date, in one transaction. Run after 09_hr_dept_transfer.sql. Safe to re-run.
--
-- * hr.separations holds the departure: one per employee (rehiring is not supported yet), with a reason from a fixed
--   list (no free text, which tends to collect sensitive detail), who recorded it and when. HR admins only, read and
--   insert; nobody can change or delete a departure through the app.
-- * Closing the current rows reuses the guards from 05, 08 and 09: the app may still only end the open row, only from
--   today on, never for its own employee number, never with a change pending, never for a current department manager.
--   The one difference: with a departure recorded for that date, no replacement row is needed (app.is_departure, 05).
-- * app.has_left() lets the API refuse sign-ins from people whose departure date has passed, without letting anyone
--   read hr.separations (it only answers yes or no about one employee number).
SET search_path TO hr, public;

CREATE TABLE IF NOT EXISTS hr.separations (
  emp_no      int PRIMARY KEY REFERENCES hr.employees,
  leave_date  date NOT NULL,
  reason      text NOT NULL CHECK (reason IN ('resignation', 'retirement', 'end_of_contract', 'dismissal', 'other')),
  recorded_by text NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT ON hr.separations TO portal_app;
ALTER TABLE hr.separations ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS separations_read_hr ON hr.separations;
DROP POLICY IF EXISTS separations_insert_hr ON hr.separations;
CREATE POLICY separations_read_hr ON hr.separations FOR SELECT TO portal_app
  USING (app.current_role() = 'hr_admin');
CREATE POLICY separations_insert_hr ON hr.separations FOR INSERT TO portal_app
  WITH CHECK (app.current_role() = 'hr_admin'
              AND leave_date >= CURRENT_DATE AND leave_date <= CURRENT_DATE + 366
              AND emp_no IS DISTINCT FROM app.current_emp_no());

-- Has this employee left (departure date today or earlier)? Runs with its owner's rights so the API can check any
-- caller, but reveals only true/false for the one number asked about.
CREATE OR REPLACE FUNCTION app.has_left(p_emp int) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, hr AS
$$ SELECT EXISTS (SELECT 1 FROM hr.separations WHERE emp_no = p_emp AND leave_date <= CURRENT_DATE) $$;
REVOKE ALL ON FUNCTION app.has_left(int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.has_left(int) TO portal_app;
