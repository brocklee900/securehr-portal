"""Manager-only views (currently: the team dashboard). Every route here needs the manager role.

A manager sees only departments they *currently* manage (dept_manager row in effect today), checked here, and
Postgres row-level security independently limits the salaries the query can read to their current staff
(db/post/02_post_migration.sql), so even a bug in the department check would not expose other departments' pay."""
from fastapi import APIRouter, Depends, HTTPException, Query

from ..auth import User, require_role
from ..dashboard import TEAM_SQL, dashboard_cache
from ..db import session

ONLY_MANAGERS = require_role("manager")
router = APIRouter(prefix="/manager", tags=["manager"], dependencies=[Depends(ONLY_MANAGERS)])


def _managed_departments(user: User) -> list[dict]:
    """Departments this manager manages today. A manager token without an employee number manages nothing."""
    if user.emp_no is None:
        return []
    with session(user, "read", "manager/departments", audit=False) as cur:
        cur.execute("""SELECT d.dept_no, d.dept_name FROM dept_manager dm JOIN departments d ON d.dept_no = dm.dept_no
                       WHERE dm.emp_no = %s AND dm.from_date <= CURRENT_DATE AND dm.to_date > CURRENT_DATE
                       ORDER BY d.dept_name""", (user.emp_no,))
        return cur.fetchall()


@router.get("/dashboard")
def team_dashboard(dept_no: str | None = Query(None, pattern=r"^d\d{3}$"), user: User = Depends(ONLY_MANAGERS)):
    """Figures for one department the caller currently manages (the first, by name, unless dept_no picks another).
    `departments` lists every department they manage, for the page's department picker."""
    managed = _managed_departments(user)
    if not managed:
        with session(user, "read", "manager/dashboard", {"departments": 0}):
            pass
        return {"departments": []}
    names = {d["dept_no"]: d["dept_name"] for d in managed}
    if dept_no is not None and dept_no not in names:
        with session(user, "denied", f"manager/dashboard/{dept_no}", {"method": "GET", "reason": "not their department"}):
            pass
        raise HTTPException(403, "You can only see the dashboard for a department you currently manage.")
    selected = dept_no or managed[0]["dept_no"]

    key = ("team", user.emp_no, selected)
    cached, generation = dashboard_cache.get(key)
    with session(user, "read", f"manager/dashboard/{selected}", {"cached": cached is not None}) as cur:
        if cached is None:
            cur.execute(TEAM_SQL, {"dept": selected})
            data = cur.fetchone()["data"]
    if cached is None:
        dashboard_cache.put(data, generation, key)   # only after the read and its audit entry committed
    return {"departments": managed, "dept_no": selected, "dept_name": names[selected], **(cached or data)}
