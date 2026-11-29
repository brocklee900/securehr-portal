from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import User, current_user, require_role
from ..db import session
from ..employee_counts import employee_count_cache

router = APIRouter(prefix="/employees", tags=["employees"])

SORT_COLUMNS = {
    "name": ("e.last_name", "e.first_name"),
    "title": ("t.title", "e.last_name", "e.first_name"),
    "department": ("d.dept_name", "e.last_name", "e.first_name"),
    "hire_date": ("e.hire_date", "e.last_name", "e.first_name"),
}


@router.get("")
def search_employees(
    q: str | None = Query(None, min_length=2, description="Name substring"),
    dept_no: str | None = None,
    title: str | None = Query(None, description="Current title substring"),
    hired_from: date | None = Query(None, description="Hired on or after this date (inclusive)"),
    hired_to: date | None = Query(None, description="Hired on or before this date (inclusive)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    sort_by: Literal["name", "title", "department", "hire_date"] = "name",
    sort_dir: Literal["asc", "desc"] = "asc",
    include_former: bool = Query(False, description="Also list people not in a department today (former employees, "
                                                     "and new hires before their start date)"),
    user: User = Depends(current_user),
):
    if hired_from and hired_to and hired_from > hired_to:
        raise HTTPException(422, "Hire date start must be on or before hire date end")
    where, params = [], {"limit": page_size, "offset": (page - 1) * page_size}
    if q:
        where.append("lower(e.first_name || ' ' || e.last_name) LIKE %(pat)s")
        params["pat"] = f"%{q.lower()}%"
    if dept_no:
        where.append("de.dept_no = %(dept)s")
        params["dept"] = dept_no
    if title:
        where.append("lower(t.title) LIKE %(title)s")
        params["title"] = f"%{title.lower()}%"
    if hired_from:
        where.append("e.hire_date >= %(hired_from)s")
        params["hired_from"] = hired_from
    if hired_to:
        where.append("e.hire_date <= %(hired_to)s")
        params["hired_to"] = hired_to
    if not include_former:
        where.append("de.emp_no IS NOT NULL")   # in a department today (the join below only matches current rows)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    base = f"""FROM employees e
      LEFT JOIN dept_emp de ON de.emp_no = e.emp_no AND de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE
      LEFT JOIN departments d ON d.dept_no = de.dept_no
      LEFT JOIN titles t ON t.emp_no = e.emp_no AND t.from_date <= CURRENT_DATE
                        AND COALESCE(t.to_date, DATE '9999-01-01') > CURRENT_DATE {clause}"""
    # Only allowlisted columns and validated directions enter the SQL ordering.
    order = ", ".join(f"{column} {sort_dir.upper()} NULLS LAST" for column in SORT_COLUMNS[sort_by])
    order += ", e.emp_no ASC"
    # Count only depends on filters and visibility, never the page size or sort order.
    count_key = (user, q.lower() if q else None, dept_no or None, title.lower() if title else None,
                 hired_from, hired_to, include_former)
    cached_total, generation = employee_count_cache.get(count_key)
    total = cached_total
    with session(user, "search", "employees", {"q": q, "dept_no": dept_no, "page": page,
                                               "title": title,
                                               "hired_from": hired_from.isoformat() if hired_from else None,
                                               "hired_to": hired_to.isoformat() if hired_to else None,
                                               "sort_by": sort_by, "sort_dir": sort_dir,
                                               "include_former": include_former}) as cur:
        cur.execute(f"SELECT e.emp_no, e.first_name, e.last_name, e.hire_date, d.dept_no, d.dept_name, t.title "
                    f"{base} ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s", params)
        items = cur.fetchall()
        if total is None:
            cur.execute(f"SELECT count(*) AS n {base}", params)
            total = cur.fetchone()["n"]
    # Publish only after the read and its audit record commit successfully.
    if cached_total is None:
        employee_count_cache.put(count_key, total, generation)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{emp_no}")
def get_employee(emp_no: int, user: User = Depends(current_user)):
    with session(user, "read", f"employees/{emp_no}") as cur:
        cur.execute("""SELECT e.emp_no, e.first_name, e.last_name, e.gender, e.hire_date, e.birth_date,
                              d.dept_no, d.dept_name, t.title
                       FROM employees e
                       LEFT JOIN dept_emp de ON de.emp_no = e.emp_no AND de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE
                       LEFT JOIN departments d ON d.dept_no = de.dept_no
                       LEFT JOIN titles t ON t.emp_no = e.emp_no
                                         AND t.from_date <= CURRENT_DATE
                                         AND COALESCE(t.to_date, DATE '9999-01-01') > CURRENT_DATE
                       WHERE e.emp_no = %s""", (emp_no,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Employee not found")
    if user.role == "employee":          # basic directory only
        row.pop("birth_date", None)
        row.pop("gender", None)
    return row


@router.get("/{emp_no}/titles")
def title_history(emp_no: int, user: User = Depends(current_user)):
    with session(user, "read", f"employees/{emp_no}/titles") as cur:
        cur.execute("SELECT title, from_date, to_date FROM titles WHERE emp_no = %s ORDER BY from_date DESC", (emp_no,))
        return cur.fetchall()


@router.get("/{emp_no}/salaries")
def salary_history(emp_no: int, user: User = Depends(require_role("manager", "hr_admin"))):
    # API check above + Postgres RLS: a manager asking about someone outside their dept gets 0 rows -> 404.
    with session(user, "read", f"employees/{emp_no}/salaries") as cur:
        cur.execute("SELECT salary, from_date, to_date FROM salaries WHERE emp_no = %s ORDER BY from_date DESC", (emp_no,))
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, "No salary data visible")
    return rows
