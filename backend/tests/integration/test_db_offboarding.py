"""Offboarding rules in Postgres (db/post/10_hr_offboarding.sql and the guards in 05/08/09), checked directly as the
API's own DB user. Tests run inside db_as, which rolls back."""
from datetime import date, timedelta

import psycopg
import pytest

TODAY = date.today()


def record(cur, emp_no=10002, leave=TODAY, reason="resignation"):
    cur.execute("INSERT INTO hr.separations (emp_no, leave_date, reason, recorded_by) VALUES (%s, %s, %s, 'it')",
                (emp_no, leave, reason))


def end_all(cur, emp_no=10002, leave=TODAY):
    for table in ("dept_emp", "titles", "salaries"):
        cur.execute(f"UPDATE hr.{table} SET to_date = %s WHERE emp_no = %s AND to_date = '9999-01-01'", (leave, emp_no))
        assert cur.rowcount == 1


def test_with_a_recorded_departure_current_rows_can_end_without_a_replacement(db_as):
    with db_as("hr_admin") as cur:
        record(cur)
        end_all(cur)
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_without_a_departure_they_cannot(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation, match="before closing"):
        end_all(cur)


def test_the_departure_date_must_match(db_as):
    with db_as("hr_admin") as cur:
        record(cur, leave=TODAY + timedelta(days=5))
        with pytest.raises(psycopg.errors.CheckViolation, match="before closing"):
            end_all(cur)    # ending today, but the departure is in 5 days


@pytest.mark.parametrize("role", ["employee", "manager", "", "admin"])
def test_only_hr_admin_can_record_a_departure(db_as, role):
    with db_as(role, emp_no=110039) as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(cur)


@pytest.mark.parametrize("leave", [TODAY - timedelta(days=1), TODAY + timedelta(days=400)])
def test_a_departure_must_be_from_today_to_a_year_ahead(db_as, leave):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(cur, leave=leave)


def test_nobody_can_record_their_own_departure(db_as):
    with db_as("hr_admin", emp_no=10002) as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(cur)


def test_reasons_come_from_a_fixed_list(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation):
        record(cur, reason="something else")


def test_one_departure_per_employee(db_as):
    with db_as("hr_admin") as cur:
        record(cur)
        with pytest.raises(psycopg.errors.UniqueViolation):
            record(cur, leave=TODAY + timedelta(days=3))


@pytest.mark.parametrize("sql", ["UPDATE hr.separations SET reason = 'other'", "DELETE FROM hr.separations"])
def test_a_departure_cannot_be_changed_or_deleted(db_as, sql):
    with db_as("hr_admin") as cur:
        record(cur)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(sql)


def test_a_current_department_manager_still_cannot_be_ended(db_as):
    with db_as("hr_admin") as cur:
        record(cur, emp_no=110039)
        with pytest.raises(psycopg.errors.CheckViolation, match="manages a department"):
            cur.execute("UPDATE hr.dept_emp SET to_date = CURRENT_DATE WHERE emp_no = 110039 AND to_date = '9999-01-01'")


def test_only_hr_can_read_departures_but_anyone_can_ask_has_left(db_as):
    with db_as("hr_admin") as cur:
        record(cur)
        cur.execute("SELECT app.has_left(10002) AS a, app.has_left(10001) AS b")
        assert cur.fetchone() == {"a": True, "b": False}
    with db_as("employee", emp_no=10002) as cur:
        cur.execute("SELECT count(*) AS n FROM hr.separations")
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT app.has_left(10002) AS a")
        assert cur.fetchone()["a"] is False   # nothing recorded in this transaction


def test_has_left_is_false_before_the_leaving_date(db_as):
    with db_as("hr_admin") as cur:
        record(cur, leave=TODAY + timedelta(days=1))
        cur.execute("SELECT app.has_left(10002) AS a")
        assert cur.fetchone()["a"] is False
