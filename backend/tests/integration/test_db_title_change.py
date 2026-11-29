"""The title-change rules in Postgres (db/post/08_hr_title_change.sql), checked directly as the API's own DB user with
the API out of the picture. Every test runs inside db_as, which rolls back. 10002: Staff since 1996-08-03."""
from datetime import date, timedelta

import psycopg
import pytest

TODAY = date.today()
OPEN = "9999-01-01"


def add(cur, emp_no=10002, title="Senior Staff", start=TODAY):
    cur.execute("INSERT INTO hr.titles VALUES (%s, %s, %s, %s)", (emp_no, title, start, OPEN))


def close(cur, emp_no=10002, end=TODAY, from_date="1996-08-03"):
    cur.execute("UPDATE hr.titles SET to_date = %s WHERE emp_no = %s AND from_date = %s", (end, emp_no, from_date))
    return cur.rowcount


def commit_checks(cur):
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_hr_admin_can_add_a_title_and_close_the_current_one(db_as):
    with db_as("hr_admin") as cur:
        add(cur)
        assert close(cur) == 1
        commit_checks(cur)


@pytest.mark.parametrize("sql", [
    "UPDATE hr.titles SET title = 'CEO' WHERE emp_no = 10002",
    "UPDATE hr.titles SET from_date = '1996-08-04' WHERE emp_no = 10002",
    "UPDATE hr.titles SET emp_no = 10001 WHERE emp_no = 10002",
    "DELETE FROM hr.titles WHERE emp_no = 10002",
])
def test_only_the_end_date_can_ever_change(db_as, sql):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        cur.execute(sql)


@pytest.mark.parametrize("role", ["employee", "manager", "", "admin", "HR_ADMIN"])
def test_only_hr_admin_can_close_a_title(db_as, role):
    with db_as(role, emp_no=110039) as cur:
        assert close(cur) == 0


def test_a_past_title_cannot_be_reopened_or_moved(db_as):
    with db_as("hr_admin") as cur:   # 10001's Senior Engineer title ended in 1995
        assert close(cur, emp_no=10001, from_date="1986-06-26", end="1990-01-01") == 0


def test_closing_needs_the_replacement_to_exist(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation, match="before closing"):
        close(cur)


@pytest.mark.parametrize("end", [TODAY - timedelta(days=1), date(1996, 8, 3)])
def test_history_cannot_be_rewritten_with_a_past_end_date(db_as, end):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation):
        close(cur, end=end)


def test_an_existing_employee_only_gets_a_new_current_title_from_today_on(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation):
        add(cur, start=TODAY - timedelta(days=1))


def test_a_second_pending_change_is_refused(db_as):
    later = TODAY + timedelta(days=30)
    with db_as("hr_admin") as cur:
        add(cur, start=later)
        close(cur, end=later)
        add(cur, title="Technique Leader", start=later + timedelta(days=10))
        with pytest.raises(psycopg.errors.CheckViolation, match="already has a pending"):
            close(cur, end=later + timedelta(days=10), from_date=later)


def test_two_current_titles_are_refused_at_commit(db_as):
    with db_as("hr_admin") as cur:
        add(cur)
        with pytest.raises(psycopg.errors.ExclusionViolation):
            commit_checks(cur)


def test_nobody_can_change_their_own_title(db_as):
    with db_as("hr_admin", emp_no=10002) as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        add(cur)


def test_a_new_hires_first_title_may_still_start_in_the_past(db_as):
    with db_as("hr_admin") as cur:
        cur.execute("SELECT nextval('hr.employees_emp_no_seq') AS n")
        n = cur.fetchone()["n"]
        cur.execute("INSERT INTO hr.employees VALUES (%s, '1990-01-01', 'Ada', 'Lovelace', 'F', '2020-01-01')", (n,))
        cur.execute("INSERT INTO hr.titles VALUES (%s, 'Engineer', '2020-01-01', %s)", (n, OPEN))
        commit_checks(cur)
