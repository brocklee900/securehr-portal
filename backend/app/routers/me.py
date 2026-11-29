"""Self-service: the signed-in person's own record ("My profile"). Open to every role.

The employee number comes only from the signed token (User.emp_no); there is deliberately no parameter to ask about
anyone else. Salary rows are read through row-level security, which allows a person their own rows
(db/post/07_self_service.sql); department and title history are directory data every role can already read."""
from fastapi import APIRouter, Depends, HTTPException

from ..auth import User, current_user
from ..db import session

router = APIRouter(prefix="/me", tags=["self-service"])


@router.get("/profile")
def my_profile(user: User = Depends(current_user)):
    if user.emp_no is None:
        raise HTTPException(404, "Your sign-in is not linked to an employee record, so there is no profile to show.")
    with session(user, "read", "me/profile") as cur:
        cur.execute("SELECT emp_no, first_name, last_name, gender, birth_date, hire_date FROM employees WHERE emp_no = %s",
                    (user.emp_no,))
        person = cur.fetchone()
        if person is None:
            raise HTTPException(404, "Your sign-in is linked to an employee number that does not exist.")
        cur.execute("""SELECT de.dept_no, d.dept_name, de.from_date, de.to_date FROM dept_emp de
                       JOIN departments d ON d.dept_no = de.dept_no WHERE de.emp_no = %s
                       ORDER BY de.from_date DESC""", (user.emp_no,))
        departments = cur.fetchall()
        cur.execute("SELECT title, from_date, to_date FROM titles WHERE emp_no = %s ORDER BY from_date DESC",
                    (user.emp_no,))
        titles = cur.fetchall()
        cur.execute("SELECT salary, from_date, to_date FROM salaries WHERE emp_no = %s ORDER BY from_date DESC",
                    (user.emp_no,))
        salaries = cur.fetchall()
        cur.execute("""SELECT d.dept_no, d.dept_name FROM dept_manager dm JOIN departments d ON d.dept_no = dm.dept_no
                       WHERE dm.emp_no = %s AND dm.from_date <= CURRENT_DATE AND dm.to_date > CURRENT_DATE
                       ORDER BY d.dept_name""", (user.emp_no,))
        manages = cur.fetchall()
        cur.execute("SELECT CURRENT_DATE AS today")
        today = cur.fetchone()["today"]

    def in_effect(rows):   # the row in effect today, if any (titles may have no end date)
        return next((r for r in rows if r["from_date"] <= today and (r["to_date"] is None or r["to_date"] > today)), None)

    current_dept = in_effect(departments)
    current_title = in_effect(titles)
    return {
        **person,
        "as_of": today,
        "dept_no": current_dept["dept_no"] if current_dept else None,
        "dept_name": current_dept["dept_name"] if current_dept else None,
        "title": current_title["title"] if current_title else None,
        "salary": in_effect(salaries),
        # a change HR has scheduled that has not started yet (at most one; see 05_hr_salary_adjust.sql)
        "pending_salary": next((r for r in salaries if r["from_date"] > today), None),
        "salaries": salaries,
        "titles": titles,
        "departments": departments,
        "manages": manages,
    }
