"""HR-admin-only operations: hiring, salary and title changes, department transfers, offboarding, and the HR dashboard. Every route here needs the hr_admin role. The router itself
carries that requirement, so a route added later is protected by default, and Postgres row-level security
independently refuses the same writes for any other role (db/post/04_hr_write_access.sql, 05_hr_salary_adjust.sql)."""
from datetime import date, timedelta
from typing import Literal

import hashlib
import json

import psycopg.errors
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from ..auth import User, require_role
from ..dashboard import DASHBOARD_SQL, dashboard_cache
from ..db import session, write_audit
from ..employee_counts import employee_count_cache
from ..hr_lookup import HrLookupUnavailable, is_hr_admin, ldap_uids

CURRENT = "9999-01-01"   # "still current" marker used throughout the dataset

# Titles HR can give a new hire. "Manager" is left out on purpose: managing a department is a separate record
# (dept_manager) that this flow does not create, and the manager-scoped salary rules depend on that record.
HIRE_TITLES = ("Assistant Engineer", "Engineer", "Senior Engineer", "Staff", "Senior Staff", "Technique Leader")

# Sanity limits that catch typos (an extra zero, a wrong century). They are not HR policy.
MIN_HIRE_AGE = 16
MAX_DAYS_AHEAD = 366     # a hire or a salary change may be entered up to a year before it takes effect
MAX_SALARY = 1_000_000
EARLIEST_BIRTH = date(1900, 1, 1)

ONLY_HR = require_role("hr_admin")
router = APIRouter(prefix="/hr", tags=["hr-admin"], dependencies=[Depends(ONLY_HR)])


def _age_on(day: date, born: date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


class NewEmployee(BaseModel):
    """Everything needed to fill one employee across employees, dept_emp, titles and salaries.
    emp_no is deliberately not accepted (extra fields are rejected): the database assigns it."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    first_name: str = Field(min_length=1, max_length=14)   # the migrated columns are varchar(14) / varchar(16)
    last_name: str = Field(min_length=1, max_length=16)
    gender: Literal["M", "F"]
    birth_date: date
    hire_date: date
    dept_no: str = Field(pattern=r"^d\d{3}$")
    title: str
    salary: int = Field(ge=1, le=MAX_SALARY)

    @field_validator("first_name", "last_name")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("must not contain control characters")
        return value

    @field_validator("title")
    @classmethod
    def _assignable_title(cls, value: str) -> str:
        if value not in HIRE_TITLES:
            raise ValueError("must be one of: " + ", ".join(HIRE_TITLES))
        return value

    @field_validator("birth_date")
    @classmethod
    def _plausible_birth_date(cls, value: date) -> date:
        if not EARLIEST_BIRTH <= value <= date.today():
            raise ValueError(f"must be between {EARLIEST_BIRTH} and today")
        return value

    @field_validator("hire_date")
    @classmethod
    def _plausible_hire_date(cls, value: date, info: ValidationInfo) -> date:
        if value > date.today() + timedelta(days=MAX_DAYS_AHEAD):
            raise ValueError("cannot be more than a year in the future")
        born = info.data.get("birth_date")   # absent if birth_date itself was invalid (already reported)
        if born is not None and _age_on(value, born) < MIN_HIRE_AGE:
            raise ValueError(f"employee must be at least {MIN_HIRE_AGE} on the hire date")
        return value


@router.get("/titles")
def hire_titles() -> list[str]:
    """Titles that can be given to a new hire (feeds the form's dropdown and matches the server-side check)."""
    return list(HIRE_TITLES)


HIRE_ENDPOINT = "POST /hr/employees"
IDEMPOTENCY_KEY = r"^[A-Za-z0-9_-]{8,100}$"


def _request_hash(body: NewEmployee) -> str:
    return hashlib.sha256(json.dumps(body.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


def _replay(user: User, key: str, request_hash: str, body: NewEmployee, response: Response) -> dict | None:
    """The result of an earlier hire with this key (rebuilt from the request, which must be the same), or None if the
    key is new. The same key with different details is refused."""
    with session(user, "read", "hr/idempotency", audit=False) as cur:
        cur.execute("SELECT request_hash, emp_no FROM app.idempotency_keys WHERE username = %s AND endpoint = %s "
                    "AND key = %s", (user.username, HIRE_ENDPOINT, key))
        row = cur.fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise HTTPException(422, "This Idempotency-Key was already used for a different new employee. Use a "
                                     "new key for a new hire.")
        cur.execute("SELECT dept_name FROM departments WHERE dept_no = %s", (body.dept_no,))
        dept = cur.fetchone()
        write_audit(cur, user, "replay", f"employees/{row['emp_no']}", {"idempotency_key": key})
    response.headers["Idempotent-Replayed"] = "true"
    return {"emp_no": row["emp_no"], **body.model_dump(), "dept_name": dept["dept_name"] if dept else None}


@router.post("/employees", status_code=201)
def create_employee(body: NewEmployee, response: Response, user: User = Depends(ONLY_HR),
                    idempotency_key: str | None = Header(None, pattern=IDEMPOTENCY_KEY,
                                                         description="Repeat a request with the same key and the "
                                                                     "employee is created only once")):
    """Create an employee: one row in each of employees, dept_emp, titles and salaries, all in one transaction
    (everything is saved or nothing is). Start dates all equal the hire date and end dates use the dataset's
    "current" marker, which is how every existing employee's current department, title and salary are stored.

    With an Idempotency-Key header, a repeat of the same request (double click, retry) returns the first result
    instead of hiring again (db/post/11_idempotency.sql). The portal always sends one."""
    request_hash = _request_hash(body) if idempotency_key else ""
    if idempotency_key:
        earlier = _replay(user, idempotency_key, request_hash, body, response)
        if earlier is not None:
            return earlier
    try:
        with session(user, "create", "employees", audit=False) as cur:
            cur.execute("SELECT dept_name FROM departments WHERE dept_no = %s", (body.dept_no,))
            dept = cur.fetchone()
            if dept is None:
                raise HTTPException(422, [{"type": "value_error", "loc": ["body", "dept_no"],
                                           "msg": "Unknown department"}])
            cur.execute("SELECT nextval('hr.employees_emp_no_seq') AS emp_no")
            emp_no = cur.fetchone()["emp_no"]
            cur.execute("INSERT INTO employees (emp_no, birth_date, first_name, last_name, gender, hire_date) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (emp_no, body.birth_date, body.first_name, body.last_name, body.gender, body.hire_date))
            cur.execute("INSERT INTO dept_emp (emp_no, dept_no, from_date, to_date) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.dept_no, body.hire_date, CURRENT))
            cur.execute("INSERT INTO titles (emp_no, title, from_date, to_date) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.title, body.hire_date, CURRENT))
            cur.execute("INSERT INTO salaries (emp_no, salary, from_date, to_date) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.salary, body.hire_date, CURRENT))
            # The log records who created whom and where, but not personal data (names, birth date, salary).
            write_audit(cur, user, "create", f"employees/{emp_no}",
                        {"dept_no": body.dept_no, "title": body.title})
            if idempotency_key:
                # Last, so a simultaneous request with the same key waits here for this one to commit, then fails.
                cur.execute("INSERT INTO app.idempotency_keys (username, endpoint, key, request_hash, emp_no) "
                            "VALUES (%s, %s, %s, %s, %s)",
                            (user.username, HIRE_ENDPOINT, idempotency_key, request_hash, emp_no))
    except psycopg.errors.UniqueViolation as exc:
        if idempotency_key and exc.diag.constraint_name == "idempotency_keys_pkey":
            # Lost a race with an identical request: this hire was rolled back; answer with the one that committed.
            earlier = _replay(user, idempotency_key, request_hash, body, response)
            if earlier is not None:
                return earlier
        raise HTTPException(409, "Employee number already in use: the numbering sequence is behind the data. "
                                 "Re-run db/post/04_hr_write_access.sql.") from exc
    employee_count_cache.invalidate()
    dashboard_cache.invalidate()
    return {"emp_no": emp_no, **body.model_dump(), "dept_name": dept["dept_name"]}


# ---------- Salary changes ----------
# A change adds the new salary (effective date -> '9999-01-01') and closes the current one (its to_date becomes
# the effective date), in one transaction. Rules, each also enforced in Postgres except the LDAP one:
#   * no change to your own salary, nor to another HR admin's (LDAP hr-admins group, checked live, fails closed);
#   * the effective date is today or later (history is never rewritten), at most a year ahead, and after the
#     current salary started;
#   * at most one pending change: if the current salary itself starts in the future, nothing more can be added.

def _effective_today_to_a_year_ahead(value: date) -> date:
    """Shared rule for salary and title changes: today or later (history is never rewritten), at most a year ahead."""
    if value < date.today():
        raise ValueError("cannot be in the past")
    if value > date.today() + timedelta(days=MAX_DAYS_AHEAD):
        raise ValueError("cannot be more than a year in the future")
    return value


class SalaryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    salary: int = Field(ge=1, le=MAX_SALARY)
    effective_date: date

    @field_validator("effective_date")
    @classmethod
    def _today_to_a_year_ahead(cls, value: date) -> date:
        return _effective_today_to_a_year_ahead(value)


def _who_blocks(user: User, emp_no: int, thing: str = "salary") -> str | None:
    """Why this HR admin may not change this employee's salary or title (`thing`), or None if they may.
    Raises HTTPException(503) when LDAP cannot be asked (the change is refused, never allowed)."""
    if user.emp_no is not None and user.emp_no == emp_no:
        return f"own {thing}"
    try:
        if is_hr_admin(emp_no):
            return "target is an HR admin"
    except HrLookupUnavailable as exc:
        raise HTTPException(503, "Cannot check whether this employee is an HR admin right now, so "
                                 f"{thing} changes are unavailable. Try again later.") from exc
    return None


def _block_message(blocked: str, thing: str = "salary") -> str:
    if blocked.startswith("own "):
        return f"You cannot change your own {thing}."
    return f"HR admins cannot change the {thing} of another HR admin."


def _refuse(user: User, resource: str, blocked: str, thing: str) -> HTTPException:
    """Audit a refused change (in its own transaction, so it is kept) and return the 403 to raise."""
    with session(user, "denied", resource, {"method": "POST", "reason": blocked}):
        pass
    return HTTPException(403, _block_message(blocked, thing))


def _current_and_pending(cur, emp_no: int, lock: bool = False):
    """The open ('9999-01-01') salary row, or None. With lock=True it is locked until the transaction ends, so two
    simultaneous changes for one employee run one after the other instead of both closing the same row."""
    cur.execute("SELECT salary, from_date, to_date FROM salaries WHERE emp_no = %s AND to_date = %s"
                + (" FOR UPDATE" if lock else ""), (emp_no, CURRENT))
    return cur.fetchone()


def _employee_exists(cur, emp_no: int) -> bool:
    cur.execute("SELECT 1 FROM employees WHERE emp_no = %s", (emp_no,))
    return cur.fetchone() is not None


@router.get("/employees/{emp_no}/salary-change")
def salary_change_status(emp_no: int, user: User = Depends(ONLY_HR)):
    """What the salary-change form needs: whether a change is allowed, the current salary and any pending change."""
    with session(user, "read", f"hr/employees/{emp_no}/salary-change") as cur:
        if not _employee_exists(cur, emp_no):
            raise HTTPException(404, "Employee not found")
        open_row = _current_and_pending(cur, emp_no)
        cur.execute("SELECT salary, from_date, to_date FROM salaries WHERE emp_no = %s AND from_date <= %s "
                    "ORDER BY from_date DESC LIMIT 1", (emp_no, date.today()))
        in_effect = cur.fetchone()
    pending = open_row if open_row and open_row["from_date"] > date.today() else None
    blocked = _who_blocks(user, emp_no)
    reason = _block_message(blocked) if blocked else None
    if reason is None and open_row is None:
        reason = "This employee has no current salary (they may have left), so it cannot be changed."
    elif reason is None and pending is not None:
        reason = f"A salary change is already pending (from {pending['from_date']}). Only one can be pending."
    earliest = max(date.today(), open_row["from_date"] + timedelta(days=1)) if open_row else date.today()
    return {"can_change": reason is None, "reason": reason, "current": in_effect, "pending": pending,
            "earliest_date": earliest, "latest_date": date.today() + timedelta(days=MAX_DAYS_AHEAD)}


def _field_error(field: str, msg: str) -> HTTPException:
    return HTTPException(422, [{"type": "value_error", "loc": ["body", field], "msg": msg}])


def _apply_salary_change(cur, emp_no: int, salary: int, effective: date) -> dict:
    """Inside the caller's transaction: lock the current salary, add the new one and close the current one.
    Returns the salary row that was current. Raises HTTPException (and so rolls everything back) if not allowed."""
    current = _current_and_pending(cur, emp_no, lock=True)
    if current is None:
        if not _employee_exists(cur, emp_no):
            raise HTTPException(404, "Employee not found")
        raise HTTPException(409, "This employee has no current salary (they may have left, or it was "
                                 "changed a moment ago). Reload and try again.")
    if current["from_date"] > date.today():
        raise HTTPException(409, f"A salary change is already pending (from {current['from_date']}). "
                                 "Only one can be pending.")
    if effective <= current["from_date"]:
        raise _field_error("effective_date", f"must be after {current['from_date']}, when the current "
                                             "salary started")
    if salary == current["salary"]:
        raise _field_error("salary", "is the same as the current salary")
    cur.execute("INSERT INTO salaries (emp_no, salary, from_date, to_date) VALUES (%s, %s, %s, %s)",
                (emp_no, salary, effective, CURRENT))
    cur.execute("UPDATE salaries SET to_date = %s WHERE emp_no = %s AND from_date = %s AND to_date = %s",
                (effective, emp_no, current["from_date"], CURRENT))
    if cur.rowcount != 1:      # cannot happen while the row is locked; never commit a half change
        raise HTTPException(409, "The current salary changed a moment ago. Reload and try again.")
    return current


def _database_refusal(exc: Exception, thing: str) -> HTTPException:
    """Map Postgres' own refusals (the 05/08 rules) to API errors."""
    if isinstance(exc, (psycopg.errors.UniqueViolation, psycopg.errors.ExclusionViolation)):
        return HTTPException(409, f"The {thing} changed a moment ago. Reload and try again.")
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, f"The database refused this {thing} change.")
    return HTTPException(409, getattr(exc.diag, "message_primary", None) or f"The database refused this {thing} change.")


DB_REFUSALS = (psycopg.errors.UniqueViolation, psycopg.errors.ExclusionViolation,
               psycopg.errors.InsufficientPrivilege, psycopg.errors.CheckViolation)


@router.post("/employees/{emp_no}/salaries", status_code=201)
def change_salary(emp_no: int, body: SalaryChange, user: User = Depends(ONLY_HR)):
    resource = f"employees/{emp_no}/salaries"
    blocked = _who_blocks(user, emp_no)       # asks LDAP before the transaction, so no row is locked meanwhile
    if blocked:
        raise _refuse(user, resource, blocked, "salary")
    try:
        with session(user, "update", resource, audit=False) as cur:
            current = _apply_salary_change(cur, emp_no, body.salary, body.effective_date)
            # Like hiring, the log records who changed whose salary and when it takes effect, not the amounts.
            write_audit(cur, user, "update", resource, {"effective_date": body.effective_date.isoformat()})
    except DB_REFUSALS as exc:
        raise _database_refusal(exc, "salary") from exc
    dashboard_cache.invalidate()
    return {"emp_no": emp_no, "salary": body.salary, "from_date": body.effective_date, "to_date": CURRENT,
            "previous": {"salary": current["salary"], "from_date": current["from_date"],
                         "to_date": body.effective_date}}


# ---------- Title changes (promotions) ----------
# Same shape and rules as salary changes (db/post/08_hr_title_change.sql enforces them in Postgres too), and the
# same titles a new hire can get: "Manager" needs a dept_manager record this does not create. A title change may
# carry a salary change starting the same day; both are saved together or neither is.

class TitleChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str
    effective_date: date
    salary: int | None = Field(None, ge=1, le=MAX_SALARY)   # optional raise (or cut) starting the same day

    @field_validator("title")
    @classmethod
    def _assignable_title(cls, value: str) -> str:
        if value not in HIRE_TITLES:
            raise ValueError("must be one of: " + ", ".join(HIRE_TITLES))
        return value

    @field_validator("effective_date")
    @classmethod
    def _today_to_a_year_ahead(cls, value: date) -> date:
        return _effective_today_to_a_year_ahead(value)


def _current_title(cur, emp_no: int, lock: bool = False):
    """The open ('9999-01-01') title row, or None; locked until the transaction ends with lock=True."""
    cur.execute("SELECT title, from_date, to_date FROM titles WHERE emp_no = %s AND to_date = %s"
                + (" FOR UPDATE" if lock else ""), (emp_no, CURRENT))
    return cur.fetchone()


@router.get("/employees/{emp_no}/title-change")
def title_change_status(emp_no: int, user: User = Depends(ONLY_HR)):
    """What the title-change form needs: whether a change is allowed, the title in effect, any pending change and
    the titles that can be given."""
    with session(user, "read", f"hr/employees/{emp_no}/title-change") as cur:
        if not _employee_exists(cur, emp_no):
            raise HTTPException(404, "Employee not found")
        open_row = _current_title(cur, emp_no)
        cur.execute("""SELECT title, from_date, to_date FROM titles WHERE emp_no = %s AND from_date <= CURRENT_DATE
                       AND COALESCE(to_date, DATE '9999-01-01') > CURRENT_DATE ORDER BY from_date DESC LIMIT 1""",
                    (emp_no,))
        in_effect = cur.fetchone()
    pending = open_row if open_row and open_row["from_date"] > date.today() else None
    blocked = _who_blocks(user, emp_no, "title")
    reason = _block_message(blocked, "title") if blocked else None
    if reason is None and open_row is None:
        reason = "This employee has no current title (they may have left), so it cannot be changed."
    elif reason is None and pending is not None:
        reason = f"A title change is already pending (from {pending['from_date']}). Only one can be pending."
    earliest = max(date.today(), open_row["from_date"] + timedelta(days=1)) if open_row else date.today()
    return {"can_change": reason is None, "reason": reason, "current": in_effect, "pending": pending,
            "titles": [t for t in HIRE_TITLES if not in_effect or t != in_effect["title"]],
            "earliest_date": earliest, "latest_date": date.today() + timedelta(days=MAX_DAYS_AHEAD)}


@router.post("/employees/{emp_no}/titles", status_code=201)
def change_title(emp_no: int, body: TitleChange, user: User = Depends(ONLY_HR)):
    resource = f"employees/{emp_no}/titles"
    blocked = _who_blocks(user, emp_no, "title")
    if blocked:
        raise _refuse(user, resource, blocked, "title")
    try:
        with session(user, "update", resource, audit=False) as cur:
            current = _current_title(cur, emp_no, lock=True)
            if current is None:
                if not _employee_exists(cur, emp_no):
                    raise HTTPException(404, "Employee not found")
                raise HTTPException(409, "This employee has no current title (they may have left, or it was "
                                         "changed a moment ago). Reload and try again.")
            if current["from_date"] > date.today():
                raise HTTPException(409, f"A title change is already pending (from {current['from_date']}). "
                                         "Only one can be pending.")
            if body.effective_date <= current["from_date"]:
                raise _field_error("effective_date", f"must be after {current['from_date']}, when the current "
                                                     "title started")
            if body.title == current["title"]:
                raise _field_error("title", "is the same as the current title")
            cur.execute("INSERT INTO titles (emp_no, title, from_date, to_date) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.title, body.effective_date, CURRENT))
            cur.execute("UPDATE titles SET to_date = %s WHERE emp_no = %s AND from_date = %s AND to_date = %s",
                        (body.effective_date, emp_no, current["from_date"], CURRENT))
            if cur.rowcount != 1:
                raise HTTPException(409, "The current title changed a moment ago. Reload and try again.")
            previous_salary = None
            if body.salary is not None:
                previous_salary = _apply_salary_change(cur, emp_no, body.salary, body.effective_date)
            # Titles are directory data, so the log names the new one; salary amounts are never logged.
            write_audit(cur, user, "update", resource, {"effective_date": body.effective_date.isoformat(),
                                                        "title": body.title, "with_salary": body.salary is not None})
    except DB_REFUSALS as exc:
        raise _database_refusal(exc, "title") from exc
    dashboard_cache.invalidate()
    employee_count_cache.invalidate()   # search counts filter on the current title
    result = {"emp_no": emp_no, "title": body.title, "from_date": body.effective_date, "to_date": CURRENT,
              "previous": {"title": current["title"], "from_date": current["from_date"], "to_date": body.effective_date}}
    if previous_salary is not None:
        result["salary"] = {"salary": body.salary, "previous": previous_salary["salary"]}
    return result


# ---------- Department transfers ----------
# Same shape and rules as salary and title changes (db/post/09_hr_dept_transfer.sql enforces them in Postgres too),
# plus: a current department manager cannot be moved (their manager record would stay with the old department).
# Which manager sees an employee's salary follows the department in effect today, so a scheduled transfer moves that
# access on its start date, not when it is entered.

class Transfer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dept_no: str = Field(pattern=r"^d\d{3}$")
    effective_date: date

    @field_validator("effective_date")
    @classmethod
    def _today_to_a_year_ahead(cls, value: date) -> date:
        return _effective_today_to_a_year_ahead(value)


def _current_membership(cur, emp_no: int, lock: bool = False):
    """The open ('9999-01-01') department membership, with the department's name, or None."""
    cur.execute("""SELECT de.dept_no, d.dept_name, de.from_date, de.to_date FROM dept_emp de
                   JOIN departments d ON d.dept_no = de.dept_no
                   WHERE de.emp_no = %s AND de.to_date = %s""" + (" FOR UPDATE OF de" if lock else ""),
                (emp_no, CURRENT))
    return cur.fetchone()


def _managed_now_or_later(cur, emp_no: int) -> list[str]:
    cur.execute("""SELECT d.dept_name FROM dept_manager dm JOIN departments d ON d.dept_no = dm.dept_no
                   WHERE dm.emp_no = %s AND dm.to_date > CURRENT_DATE ORDER BY d.dept_name""", (emp_no,))
    return [r["dept_name"] for r in cur.fetchall()]


def _manager_message(names: list[str]) -> str:
    return (f"This employee manages {', '.join(names)}. Change that department's manager before moving them, or they "
            "would keep managing it (and seeing its salaries) from another department.")


@router.get("/employees/{emp_no}/transfer")
def transfer_status(emp_no: int, user: User = Depends(ONLY_HR)):
    """What the transfer form needs: whether a transfer is allowed, the department in effect, any pending transfer
    and the departments to choose from."""
    with session(user, "read", f"hr/employees/{emp_no}/transfer") as cur:
        if not _employee_exists(cur, emp_no):
            raise HTTPException(404, "Employee not found")
        open_row = _current_membership(cur, emp_no)
        cur.execute("""SELECT de.dept_no, d.dept_name, de.from_date, de.to_date FROM dept_emp de
                       JOIN departments d ON d.dept_no = de.dept_no
                       WHERE de.emp_no = %s AND de.from_date <= CURRENT_DATE AND de.to_date > CURRENT_DATE
                       ORDER BY de.from_date DESC LIMIT 1""", (emp_no,))
        in_effect = cur.fetchone()
        manages = _managed_now_or_later(cur, emp_no)
        cur.execute("SELECT dept_no, dept_name FROM departments ORDER BY dept_name")
        departments = cur.fetchall()
    pending = open_row if open_row and open_row["from_date"] > date.today() else None
    blocked = _who_blocks(user, emp_no, "department")
    reason = _block_message(blocked, "department") if blocked else None
    if reason is None and open_row is None:
        reason = "This employee has no current department (they may have left), so they cannot be transferred."
    elif reason is None and manages:
        reason = _manager_message(manages)
    elif reason is None and pending is not None:
        reason = (f"A transfer to {pending['dept_name']} is already pending (from {pending['from_date']}). "
                  "Only one can be pending.")
    current_dept = open_row["dept_no"] if open_row else None
    earliest = max(date.today(), open_row["from_date"] + timedelta(days=1)) if open_row else date.today()
    return {"can_change": reason is None, "reason": reason, "current": in_effect, "pending": pending,
            "departments": [d for d in departments if d["dept_no"] != current_dept],
            "earliest_date": earliest, "latest_date": date.today() + timedelta(days=MAX_DAYS_AHEAD)}


@router.post("/employees/{emp_no}/departments", status_code=201)
def transfer(emp_no: int, body: Transfer, user: User = Depends(ONLY_HR)):
    resource = f"employees/{emp_no}/departments"
    blocked = _who_blocks(user, emp_no, "department")
    if blocked:
        raise _refuse(user, resource, blocked, "department")
    try:
        with session(user, "update", resource, audit=False) as cur:
            current = _current_membership(cur, emp_no, lock=True)
            if current is None:
                if not _employee_exists(cur, emp_no):
                    raise HTTPException(404, "Employee not found")
                raise HTTPException(409, "This employee has no current department (they may have left, or it was "
                                         "changed a moment ago). Reload and try again.")
            manages = _managed_now_or_later(cur, emp_no)
            if manages:
                raise HTTPException(409, _manager_message(manages))
            if current["from_date"] > date.today():
                raise HTTPException(409, f"A transfer to {current['dept_name']} is already pending (from "
                                         f"{current['from_date']}). Only one can be pending.")
            if body.effective_date <= current["from_date"]:
                raise _field_error("effective_date", f"must be after {current['from_date']}, when the current "
                                                     "department membership started")
            if body.dept_no == current["dept_no"]:
                raise _field_error("dept_no", "is the employee's current department")
            cur.execute("SELECT dept_name FROM departments WHERE dept_no = %s", (body.dept_no,))
            target = cur.fetchone()
            if target is None:
                raise _field_error("dept_no", "Unknown department")
            cur.execute("INSERT INTO dept_emp (emp_no, dept_no, from_date, to_date) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.dept_no, body.effective_date, CURRENT))
            cur.execute("UPDATE dept_emp SET to_date = %s WHERE emp_no = %s AND dept_no = %s AND from_date = %s "
                        "AND to_date = %s", (body.effective_date, emp_no, current["dept_no"], current["from_date"], CURRENT))
            if cur.rowcount != 1:
                raise HTTPException(409, "The current department changed a moment ago. Reload and try again.")
            write_audit(cur, user, "update", resource, {"effective_date": body.effective_date.isoformat(),
                                                        "from_dept": current["dept_no"], "to_dept": body.dept_no})
    except DB_REFUSALS as exc:
        raise _database_refusal(exc, "department") from exc
    dashboard_cache.invalidate()
    employee_count_cache.invalidate()   # search counts filter on the current department
    return {"emp_no": emp_no, "dept_no": body.dept_no, "dept_name": target["dept_name"],
            "from_date": body.effective_date, "to_date": CURRENT,
            "previous": {"dept_no": current["dept_no"], "dept_name": current["dept_name"],
                         "from_date": current["from_date"], "to_date": body.effective_date}}


# ---------- Offboarding ----------
# Ends the current department, title and salary on the leaving date and records the departure, in one transaction
# (db/post/10_hr_offboarding.sql). Same people rules as the other changes; refused for current department managers
# and while any change is pending. From the leaving date the API refuses the person's sign-ins; their directory
# account, which also opens Gitea and Jenkins, is IT's to disable (the checklist below).

LEAVE_REASONS = {"resignation": "Resignation", "retirement": "Retirement", "end_of_contract": "End of contract",
                 "dismissal": "Dismissal", "other": "Other"}


class Offboarding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leave_date: date   # the first day they are no longer employed
    reason: Literal["resignation", "retirement", "end_of_contract", "dismissal", "other"]

    @field_validator("leave_date")
    @classmethod
    def _today_to_a_year_ahead(cls, value: date) -> date:
        return _effective_today_to_a_year_ahead(value)


def _it_checklist(emp_no: int) -> list[str]:
    try:
        accounts = ", ".join(ldap_uids(emp_no)) or None
    except HrLookupUnavailable:
        accounts = None
    who = f"the directory account {accounts}" if accounts else f"the directory account with employee number {emp_no}"
    return [
        f"Disable {who} in LDAP and remove it from every group (hr-admins, managers, employees).",
        "In Keycloak (securehr realm), sign the user out of all sessions.",
        "In Gitea, revoke the user's access tokens and remove any repository access.",
        "Portal access closes automatically on the leaving date; check nothing else still uses the account.",
    ]


def _open_rows(cur, emp_no: int, lock: bool = False) -> dict:
    """The open ('9999-01-01') department, title and salary rows (any may be None)."""
    suffix = " FOR UPDATE" if lock else ""
    cur.execute("SELECT dept_no, from_date FROM dept_emp WHERE emp_no = %s AND to_date = %s" + suffix, (emp_no, CURRENT))
    dept = cur.fetchone()
    cur.execute("SELECT title, from_date FROM titles WHERE emp_no = %s AND to_date = %s" + suffix, (emp_no, CURRENT))
    title = cur.fetchone()
    cur.execute("SELECT salary, from_date FROM salaries WHERE emp_no = %s AND to_date = %s" + suffix, (emp_no, CURRENT))
    salary = cur.fetchone()
    return {"department": dept, "title": title, "salary": salary}


def _offboarding_problem(cur, emp_no: int, rows: dict) -> str | None:
    """Why this employee cannot be offboarded right now (beyond the people rules), or None."""
    if rows["department"] is None:
        return "This employee is not in a department, so there is nothing to end (they may already have left)."
    manages = _managed_now_or_later(cur, emp_no)
    if manages:
        return (f"This employee manages {', '.join(manages)}. Change that department's manager before offboarding "
                "them.")
    pending = [(kind, r["from_date"]) for kind, r in rows.items() if r and r["from_date"] > date.today()]
    if pending:
        kind, start = pending[0]
        return (f"This employee has a {kind} change scheduled from {start}. Offboarding is refused while changes "
                "are pending.")
    return None


def _separation(cur, emp_no: int):
    cur.execute("SELECT leave_date, reason, recorded_by, recorded_at FROM separations WHERE emp_no = %s", (emp_no,))
    return cur.fetchone()


@router.get("/employees/{emp_no}/offboarding")
def offboarding_status(emp_no: int, user: User = Depends(ONLY_HR)):
    """What the offboarding box needs: a recorded departure (with the IT checklist), or whether one can be recorded."""
    with session(user, "read", f"hr/employees/{emp_no}/offboarding") as cur:
        if not _employee_exists(cur, emp_no):
            raise HTTPException(404, "Employee not found")
        departure = _separation(cur, emp_no)
        rows = _open_rows(cur, emp_no)
        problem = None if departure else _offboarding_problem(cur, emp_no, rows)
    if departure:
        return {"can_offboard": False, "reason": None, "departure": departure, "checklist": _it_checklist(emp_no),
                "reasons": LEAVE_REASONS}
    blocked = _who_blocks(user, emp_no, "employment")
    reason = _block_message(blocked, "employment") if blocked else problem
    starts = [r["from_date"] for r in rows.values() if r]
    earliest = max([date.today()] + [d + timedelta(days=1) for d in starts])
    return {"can_offboard": reason is None, "reason": reason, "departure": None, "checklist": None,
            "reasons": LEAVE_REASONS, "earliest_date": earliest,
            "latest_date": date.today() + timedelta(days=MAX_DAYS_AHEAD)}


@router.post("/employees/{emp_no}/offboarding", status_code=201)
def offboard(emp_no: int, body: Offboarding, user: User = Depends(ONLY_HR)):
    resource = f"employees/{emp_no}/offboarding"
    blocked = _who_blocks(user, emp_no, "employment")
    if blocked:
        raise _refuse(user, resource, blocked, "employment")
    try:
        with session(user, "offboard", resource, audit=False) as cur:
            if not _employee_exists(cur, emp_no):
                raise HTTPException(404, "Employee not found")
            if _separation(cur, emp_no):
                raise HTTPException(409, "This employee's departure is already recorded.")
            rows = _open_rows(cur, emp_no, lock=True)
            problem = _offboarding_problem(cur, emp_no, rows)
            if problem:
                raise HTTPException(409, problem)
            for kind, row in rows.items():
                if row and body.leave_date <= row["from_date"]:
                    raise _field_error("leave_date", f"must be after {row['from_date']}, when the current {kind} "
                                                     "started")
            cur.execute("INSERT INTO separations (emp_no, leave_date, reason, recorded_by) VALUES (%s, %s, %s, %s)",
                        (emp_no, body.leave_date, body.reason, user.username))
            ended = []
            for table, kind in (("dept_emp", "department"), ("titles", "title"), ("salaries", "salary")):
                if rows[kind]:
                    cur.execute(f"UPDATE {table} SET to_date = %s WHERE emp_no = %s AND to_date = %s",
                                (body.leave_date, emp_no, CURRENT))
                    if cur.rowcount != 1:
                        raise HTTPException(409, "The record changed a moment ago. Reload and try again.")
                    ended.append(kind)
            write_audit(cur, user, "offboard", resource, {"leave_date": body.leave_date.isoformat(),
                                                          "reason": body.reason, "ended": ended})
    except DB_REFUSALS as exc:
        raise _database_refusal(exc, "employment") from exc
    dashboard_cache.invalidate()
    employee_count_cache.invalidate()
    return {"emp_no": emp_no, "leave_date": body.leave_date, "reason": body.reason, "ended": ended,
            "checklist": _it_checklist(emp_no)}


# ---------- Dashboard ----------

@router.get("/dashboard")
def hr_dashboard(user: User = Depends(ONLY_HR)):
    """Headcount, salary, hiring and gender-pay figures for the HR dashboard (see app/dashboard.py).
    Every request is audited, including ones answered from the cache."""
    cached, generation = dashboard_cache.get()
    with session(user, "read", "hr/dashboard", {"cached": cached is not None}) as cur:
        if cached is None:
            cur.execute(DASHBOARD_SQL)
            data = cur.fetchone()["data"]
    if cached is not None:
        return cached
    dashboard_cache.put(data, generation)   # only after the read and its audit entry committed
    return data
