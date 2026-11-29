"""Manager team dashboard: GET /manager/dashboard. Expected figures worked out by hand from seed.sql:
  110039 (bob) manages Marketing d001: 10001 88958, 10002 72527, 110022 84000, 110039 75000 (all current);
  110114 manages Finance d002; 110022 managed Marketing until 1991 (former manager)."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

from app.dashboard import TEAM_SQL

TODAY = date.today()


def team(client, headers, **params):
    return client.get("/manager/dashboard", headers=headers, params=params)


def test_a_manager_sees_their_current_department(client, mgr):
    d = team(client, mgr).json()
    assert d["departments"] == [{"dept_no": "d001", "dept_name": "Marketing"}]
    assert (d["dept_no"], d["dept_name"], d["as_of"], d["headcount"]) == ("d001", "Marketing", TODAY.isoformat(), 4)
    # sorted 72527 75000 84000 88958: median (75000 + 84000) / 2; quartiles by linear interpolation
    assert d["salary"] == {"count": 4, "median": 79500, "p25": 74382, "p75": 85240}
    assert d["salary_bands"] == [{"band_from": 70000, "band_to": 80000, "headcount": 2},
                                 {"band_from": 80000, "band_to": 90000, "headcount": 2}]
    assert d["by_title"] == [{"title": "Staff", "headcount": 2, "median_salary": 80743},
                             {"title": "Manager", "headcount": 2, "median_salary": 79500}]
    assert d["hires_by_year"] == [{"year": 1985, "hires": 2}, {"year": 1986, "hires": 2}]
    assert d["pending_changes"] == []
    assert [p["emp_no"] for p in d["newest"]] == [10001, 110039, 10002, 110022]
    assert d["newest"][0] == {"emp_no": 10001, "first_name": "Georgi", "last_name": "Facello", "title": "Staff",
                              "hire_date": "1986-06-26"}


def test_another_manager_sees_only_their_own_department(client):
    finance = bearer(make_token("it.dana", ["manager"], emp_no=110114))
    d = team(client, finance).json()
    assert (d["dept_no"], d["headcount"]) == ("d002", 4)
    assert {p["emp_no"] for p in d["newest"]} == {10003, 10004, 10005, 110114}   # 10005 moved in from Marketing


@pytest.mark.usefixtures("salary_restore")
def test_salary_changes_hr_has_scheduled_show_as_upcoming(client, hr, mgr):
    assert team(client, mgr).json()["pending_changes"] == []                       # now cached
    later = TODAY + timedelta(days=30)
    assert client.post("/hr/employees/10002/salaries", headers=hr,
                       json={"salary": 80000, "effective_date": later.isoformat()}).status_code == 201
    d = team(client, mgr).json()                                                   # cache cleared by the change
    assert d["pending_changes"] == [{"emp_no": 10002, "first_name": "Bezalel", "last_name": "Simmel",
                                     "current_salary": 72527, "new_salary": 80000,
                                     "effective_date": later.isoformat()}]
    assert d["salary"]["median"] == 79500                                          # not in effect yet


@pytest.mark.parametrize("who", [
    pytest.param(("it.ex", 110022), id="former-manager"),
    pytest.param(("it.nobody", None), id="no-employee-number"),
])
def test_managers_without_a_current_department_get_an_empty_dashboard(client, who):
    name, emp_no = who
    assert team(client, bearer(make_token(name, ["manager"], emp_no=emp_no))).json() == {"departments": []}


def test_asking_for_another_department_is_refused_and_audited(client, hr):
    name = f"it.mgr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["manager"], emp_no=110039))
    response = team(client, me, dept_no="d002")
    assert response.status_code == 403 and "currently manage" in response.json()["detail"]
    (row,) = client.get("/audit", params={"username": name, "action": "denied"}, headers=hr).json()["items"]
    assert row["resource"] == "manager/dashboard/d002"
    assert row["detail"] == {"method": "GET", "reason": "not their department"}


def test_a_malformed_department_code_is_rejected(client, mgr):
    assert team(client, mgr, dept_no="d001'; --").status_code == 422


@pytest.mark.parametrize("who", ["hr", "emp"])
def test_only_managers_can_see_the_team_dashboard(client, request, who):
    assert team(client, request.getfixturevalue(who)).status_code == 403


def test_the_team_dashboard_needs_a_login(client):
    assert client.get("/manager/dashboard").status_code == 401


def test_every_view_is_audited_even_from_the_cache(client, hr):
    name = f"it.mgr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["manager"], emp_no=110039))
    team(client, me)
    team(client, me)
    rows = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert sorted((r["action"], r["resource"], r["detail"]["cached"]) for r in rows) == [
        ("read", "manager/dashboard/d001", False), ("read", "manager/dashboard/d001", True)]


def test_row_level_security_hides_other_departments_pay_even_without_the_api_check(db_as):
    """Run the team query for Finance as Marketing's manager, straight in Postgres (as if the API's department check
    had a bug): the directory is public, so headcount shows, but not a single Finance salary is readable."""
    with db_as("manager", emp_no=110039) as cur:
        cur.execute(TEAM_SQL, {"dept": "d002"})
        d = cur.fetchone()["data"]
    assert d["headcount"] == 4
    assert d["salary"]["count"] == 0 and d["salary_bands"] == [] and d["pending_changes"] == []
    assert all(t["median_salary"] is None for t in d["by_title"])
