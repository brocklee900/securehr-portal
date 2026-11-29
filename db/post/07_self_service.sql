-- Lets everyone read their own salary history (the "My profile" page). Run after 05_hr_salary_adjust.sql. Safe to re-run.
--
-- Until now an employee could read no salary rows at all, not even their own. This adds one more SELECT policy on
-- hr.salaries: a request with a known portal role may read the rows whose emp_no is the request's own employee number
-- (app.emp_no, which the API takes from the signed token). Policies are OR'ed, so HR still reads everything and
-- managers still read their current staff; for everyone the change is "plus your own rows".
--   * Unknown or empty roles still read nothing.
--   * A token without an employee number reads nothing more (app.current_emp_no() is NULL, and NULL = x is never true).
--   * Read only: no INSERT/UPDATE rights are added, so nobody can change their own salary (05 refuses that too).
-- Side effect, intended: a manager, including a former manager, can now read their own salary through the salary
-- history endpoint as well. Regular employees still get 403 there (an API rule); they use GET /me/profile.
SET search_path TO hr, public;

DROP POLICY IF EXISTS salaries_self ON hr.salaries;
CREATE POLICY salaries_self ON hr.salaries FOR SELECT TO portal_app
  USING (app.current_role() IN ('employee', 'manager', 'hr_admin') AND emp_no = app.current_emp_no());
