"""Department-transfer rules in Postgres (db/post/09_hr_dept_transfer.sql), checked directly as the API's own DB user.
Most tests run inside db_as, which rolls back. 10002: Marketing (d001) since 1996-08-03; 110039 manages Marketing."""
from datetime import date, timedelta

import psycopg
import pytest

TODAY = date.today()
OPEN = "9999-01-01"


def add(cur, emp_no=10002, dept_no="d002", start=TODAY):
    cur.execute("INSERT INTO hr.dept_emp VALUES (%s, %s, %s, %s)", (emp_no, dept_no, start, OPEN))


def close(cur, emp_no=10002, end=TODAY, dept_no="d001", from_date="1996-08-03"):
    cur.execute("UPDATE hr.dept_emp SET to_date = %s WHERE emp_no = %s AND dept_no = %s AND from_date = %s",
                (end, emp_no, dept_no, from_date))
    return cur.rowcount


def commit_checks(cur):
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_hr_admin_can_add_a_membership_and_close_the_current_one(db_as):
    with db_as("hr_admin") as cur:
        add(cur)
        assert close(cur) == 1
        commit_checks(cur)


@pytest.mark.parametrize("sql", [
    "UPDATE hr.dept_emp SET dept_no = 'd003' WHERE emp_no = 10002",
    "UPDATE hr.dept_emp SET from_date = '1996-08-04' WHERE emp_no = 10002",
    "UPDATE hr.dept_emp SET emp_no = 10001 WHERE emp_no = 10002",
    "DELETE FROM hr.dept_emp WHERE emp_no = 10002",
])
def test_only_the_end_date_can_ever_change(db_as, sql):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        cur.execute(sql)


@pytest.mark.parametrize("role", ["employee", "manager", "", "admin", "HR_ADMIN"])
def test_only_hr_admin_can_close_a_membership(db_as, role):
    with db_as(role, emp_no=110039) as cur:
        assert close(cur) == 0


def test_closing_needs_the_replacement_to_exist(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation, match="before closing"):
        close(cur)


@pytest.mark.parametrize("end", [TODAY - timedelta(days=1), date(1996, 8, 3)])
def test_history_cannot_be_rewritten_with_a_past_end_date(db_as, end):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation):
        close(cur, end=end)


def test_an_existing_employee_only_moves_from_today_on(db_as):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.CheckViolation):
        add(cur, start=TODAY - timedelta(days=1))


def test_a_second_pending_transfer_is_refused(db_as):
    later = TODAY + timedelta(days=30)
    with db_as("hr_admin") as cur:
        add(cur, start=later)
        close(cur, end=later)
        add(cur, dept_no="d003", start=later + timedelta(days=10))
        with pytest.raises(psycopg.errors.CheckViolation, match="already has a pending"):
            close(cur, end=later + timedelta(days=10), dept_no="d002", from_date=later)


def test_two_current_departments_are_refused_at_commit(db_as):
    with db_as("hr_admin") as cur:
        add(cur)
        with pytest.raises(psycopg.errors.ExclusionViolation):
            commit_checks(cur)


def test_nobody_can_move_themselves(db_as):
    with db_as("hr_admin", emp_no=10002) as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        add(cur)


def test_a_current_department_manager_cannot_be_moved(db_as):
    with db_as("hr_admin") as cur:
        add(cur, emp_no=110039)
        with pytest.raises(psycopg.errors.CheckViolation, match="manages a department"):
            close(cur, emp_no=110039, from_date="1991-10-01")


def test_a_former_department_can_be_joined_again(db_as):
    with db_as("hr_admin") as cur:   # 10005 was in Marketing 1989-1990; the widened key allows a second membership
        add(cur, emp_no=10005, dept_no="d001")
        assert close(cur, emp_no=10005, dept_no="d002", from_date="1990-01-01") == 1
        commit_checks(cur)


@pytest.mark.usefixtures("dept_restore")
def test_manager_salary_access_follows_the_department_in_effect_today(db_as, dept_restore):
    """A transfer scheduled for next month (set up directly as the owner) must not move salary access yet."""
    later = TODAY + timedelta(days=30)
    with dept_restore.transaction():
        dept_restore.execute("INSERT INTO hr.dept_emp VALUES (10002, 'd002', %s, %s)", (later, OPEN))
        dept_restore.execute("UPDATE hr.dept_emp SET to_date = %s WHERE emp_no = 10002 AND dept_no = 'd001'", (later,))

    def sees_10002(manager):
        with db_as("manager", emp_no=manager) as cur:
            cur.execute("SELECT count(*) AS n FROM hr.salaries WHERE emp_no = 10002")
            return cur.fetchone()["n"] > 0
    assert sees_10002(110039) is True       # Marketing's manager until the move
    assert sees_10002(110114) is False      # Finance's manager only from the start date
