"""My profile: GET /me/profile. Figures from seed.sql: 10002 Bezalel Simmel (the `emp` fixture's employee number),
10005 Kyoichi Maliniak (moved Marketing -> Finance in 1990, Engineer -> Senior Engineer in 1995), 110039 bob."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

TODAY = date.today()


def profile(client, headers):
    return client.get("/me/profile", headers=headers)


def test_an_employee_sees_their_own_record(client, emp):
    response = profile(client, emp)
    assert response.status_code == 200
    p = response.json()
    assert {k: p[k] for k in ("emp_no", "first_name", "last_name", "gender", "birth_date", "hire_date")} == {
        "emp_no": 10002, "first_name": "Bezalel", "last_name": "Simmel", "gender": "F",
        "birth_date": "1964-06-02", "hire_date": "1985-11-21"}
    assert (p["as_of"], p["dept_no"], p["dept_name"], p["title"]) == (TODAY.isoformat(), "d001", "Marketing", "Staff")
    assert p["salary"] == {"salary": 72527, "from_date": "2001-08-02", "to_date": "9999-01-01"}
    assert p["pending_salary"] is None
    assert [s["salary"] for s in p["salaries"]] == [72527, 65828]              # newest first
    assert p["titles"] == [{"title": "Staff", "from_date": "1996-08-03", "to_date": "9999-01-01"}]
    assert p["manages"] == []


def test_history_across_departments_and_titles(client):
    me = bearer(make_token("it.kyoichi", ["employee"], emp_no=10005))
    p = profile(client, me).json()
    assert [(d["dept_name"], d["from_date"], d["to_date"]) for d in p["departments"]] == [
        ("Finance", "1990-01-01", "9999-01-01"), ("Marketing", "1989-09-12", "1990-01-01")]
    assert (p["dept_name"], p["title"]) == ("Finance", "Senior Engineer")
    assert [t["title"] for t in p["titles"]] == ["Senior Engineer", "Engineer"]


def test_a_manager_sees_which_departments_they_manage(client, mgr):
    p = profile(client, mgr).json()
    assert (p["emp_no"], p["manages"]) == (110039, [{"dept_no": "d001", "dept_name": "Marketing"}])
    assert [s["salary"] for s in p["salaries"]] == [75000, 70000]


def test_an_hr_admin_with_an_employee_number_gets_a_profile_too(client):
    me = bearer(make_token("it.hr.linked", ["hr_admin"], emp_no=10004))
    assert profile(client, me).json()["emp_no"] == 10004


@pytest.mark.usefixtures("salary_restore")
def test_a_scheduled_raise_shows_as_pending_until_it_starts(client, hr, emp):
    later = TODAY + timedelta(days=30)
    assert client.post("/hr/employees/10002/salaries", headers=hr,
                       json={"salary": 80000, "effective_date": later.isoformat()}).status_code == 201
    p = profile(client, emp).json()
    assert p["salary"]["salary"] == 72527                                       # still in effect
    assert p["pending_salary"] == {"salary": 80000, "from_date": later.isoformat(), "to_date": "9999-01-01"}
    assert p["salaries"][0]["salary"] == 80000                                  # listed first, newest first


@pytest.mark.parametrize("emp_no,message", [(None, "not linked"), (999999, "does not exist")])
def test_no_linked_employee_means_no_profile(client, emp_no, message):
    response = profile(client, bearer(make_token("it.unlinked", ["employee"], emp_no=emp_no)))
    assert response.status_code == 404 and message in response.json()["detail"]


def test_the_profile_needs_a_login(client):
    assert client.get("/me/profile").status_code == 401


def test_there_is_no_way_to_ask_for_someone_elses_profile(client, emp):
    # extra query parameters are ignored; the employee number only ever comes from the token
    assert profile(client, emp).json()["emp_no"] == 10002
    assert client.get("/me/profile", params={"emp_no": 10001}, headers=emp).json()["emp_no"] == 10002
    assert client.get("/me/profile/10001", headers=emp).status_code == 404


def test_viewing_your_profile_is_audited(client, hr):
    name = f"it.self.{uuid.uuid4().hex[:8]}"
    profile(client, bearer(make_token(name, ["employee"], emp_no=10003)))
    (row,) = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert (row["action"], row["resource"], row["role"]) == ("read", "me/profile", "employee")


def test_employees_still_cannot_use_the_staff_salary_endpoint(client, emp):
    """Their own pay comes through /me/profile; the general salary endpoint stays manager/HR-only."""
    assert client.get("/employees/10002/salaries", headers=emp).status_code == 403
