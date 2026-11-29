"""HR dashboard: GET /hr/dashboard. Expected figures are worked out by hand from seed.sql:
  current staff 8 (Finance 4, Marketing 4, Research 0); current salaries 42283 43616 72527 75000 76000 84000 88958 94692;
  women 10002 110022 110114, men 10001 10003 10004 10005 110039; hires 1985: 3, 1986: 4, 1989: 1."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

from app.dashboard import DASHBOARD_SQL

TODAY = date.today()


def dashboard(client, headers):
    response = client.get("/hr/dashboard", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_headline_figures(client, hr):
    d = dashboard(client, hr)
    assert d["as_of"] == TODAY.isoformat()
    assert (d["headcount"], d["departments"]) == (8, 3)
    # median of the 8 = (75000 + 76000) / 2; quartiles by linear interpolation (percentile_cont); mean 72134.5 rounds up
    assert d["salary"] == {"count": 8, "median": 75500, "p25": 65299, "p75": 85240, "mean": 72135}
    assert d["gender"] == {"female": 3, "male": 5, "female_median": 76000, "male_median": 75000}


def test_by_department(client, hr):
    rows = {r["dept_no"]: r for r in dashboard(client, hr)["by_department"]}
    assert [r["dept_name"] for r in dashboard(client, hr)["by_department"]] == ["Finance", "Marketing", "Research"]
    assert rows["d001"] == {"dept_no": "d001", "dept_name": "Marketing", "headcount": 4, "median_salary": 79500,
                            "p25": 74382, "p75": 85240, "female": 2, "male": 2, "female_median": 78264,
                            "male_median": 81979}
    assert (rows["d002"]["headcount"], rows["d002"]["median_salary"]) == (4, 59808)
    assert (rows["d002"]["female_median"], rows["d002"]["male_median"]) == (76000, 43616)
    # 10005 moved from Marketing to Finance in 1990: counted once, in Finance only
    assert rows["d003"] == {"dept_no": "d003", "dept_name": "Research", "headcount": 0, "median_salary": None,
                            "p25": None, "p75": None, "female": 0, "male": 0, "female_median": None,
                            "male_median": None}


def test_by_title_ranked_by_median(client, hr):
    rows = dashboard(client, hr)["by_title"]
    assert [(r["title"], r["headcount"], r["median_salary"]) for r in rows] == [
        ("Staff", 2, 80743), ("Manager", 3, 76000), ("Senior Engineer", 2, 69154), ("Engineer", 1, 42283)]
    assert all(r["title"] != "Engineer" or r["headcount"] == 1 for r in rows)   # 10005's past title is not current


def test_hires_by_year_includes_empty_years(client, hr):
    assert dashboard(client, hr)["hires_by_year"] == [
        {"year": 1985, "hires": 3}, {"year": 1986, "hires": 4}, {"year": 1987, "hires": 0},
        {"year": 1988, "hires": 0}, {"year": 1989, "hires": 1}]


@pytest.mark.usefixtures("salary_restore")
def test_a_salary_change_shows_at_once_but_a_pending_one_only_when_it_takes_effect(client, hr):
    assert dashboard(client, hr)["salary"]["median"] == 75500                 # cached now
    later = (TODAY + timedelta(days=30)).isoformat()
    assert client.post("/hr/employees/10003/salaries", headers=hr,
                       json={"salary": 99000, "effective_date": later}).status_code == 201
    assert dashboard(client, hr)["salary"]["median"] == 75500                 # pending: not counted yet
    assert client.post("/hr/employees/10002/salaries", headers=hr,
                       json={"salary": 90000, "effective_date": TODAY.isoformat()}).status_code == 201
    # today's change counts immediately (cache cleared): 72527 -> 90000 moves 76000 and 84000 to the middle
    assert dashboard(client, hr)["salary"]["median"] == 80000


@pytest.mark.usefixtures("hire_cleanup")
def test_a_new_hire_counts_from_their_start_date(client, hr):
    before = dashboard(client, hr)
    hire = {"first_name": "Ada", "last_name": "Lovelace", "gender": "F", "birth_date": "1990-12-10",
            "dept_no": "d003", "title": "Engineer", "salary": 85000}
    assert client.post("/hr/employees", headers=hr, json={**hire, "hire_date": TODAY.isoformat()}).status_code == 201
    after = dashboard(client, hr)
    assert after["headcount"] == before["headcount"] + 1
    assert {r["dept_no"]: r["headcount"] for r in after["by_department"]}["d003"] == 1
    assert after["hires_by_year"][-1] == {"year": TODAY.year, "hires": 1}
    future = (TODAY + timedelta(days=60)).isoformat()
    assert client.post("/hr/employees", headers=hr,
                       json={**hire, "first_name": "Grace", "hire_date": future}).status_code == 201
    assert dashboard(client, hr)["headcount"] == after["headcount"]          # starts later: not on staff yet


@pytest.mark.parametrize("who", ["mgr", "emp"])
def test_only_hr_admin_can_see_the_dashboard(client, request, who):
    assert client.get("/hr/dashboard", headers=request.getfixturevalue(who)).status_code == 403


def test_the_dashboard_needs_a_login(client):
    assert client.get("/hr/dashboard").status_code == 401


def test_every_view_is_audited_even_from_the_cache(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["hr_admin"]))
    dashboard(client, me)
    dashboard(client, me)
    rows = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert sorted((r["action"], r["resource"], r["detail"]["cached"]) for r in rows) == [
        ("read", "hr/dashboard", False), ("read", "hr/dashboard", True)]


@pytest.mark.parametrize("role,emp_no,salaries", [("manager", 110039, 4), ("employee", 10002, 1), ("", None, 0)])
def test_row_level_security_still_limits_the_figures_without_the_api(db_as, role, emp_no, salaries):
    """Run the dashboard query directly as the API's DB user: if the HR-only check were ever bypassed, a manager
    would only aggregate their own department's salaries, an employee only their own, and unknown roles none."""
    with db_as(role, emp_no=emp_no) as cur:
        cur.execute(DASHBOARD_SQL)
        assert cur.fetchone()["data"]["salary"]["count"] == salaries
