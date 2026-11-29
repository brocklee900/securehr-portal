"""Changing a title (promotions): POST /hr/employees/{n}/titles and GET /hr/employees/{n}/title-change (HR only).
Seed titles: 10002 Staff since 1996-08-03 (salary 72527); 10003 Senior Engineer; 10004 plays an HR admin (fake LDAP)."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

pytestmark = pytest.mark.usefixtures("title_restore", "salary_restore")

TODAY = date.today()
CURRENT = date(9999, 1, 1)


def promote(client, headers, emp_no=10002, title="Senior Staff", effective=TODAY, **extra):
    return client.post(f"/hr/employees/{emp_no}/titles", headers=headers,
                       json={"title": title, "effective_date": effective.isoformat(), **extra})


def titles(db, emp_no):
    return db.execute("SELECT title, from_date, to_date FROM hr.titles WHERE emp_no = %s ORDER BY from_date",
                      (emp_no,)).fetchall()


def salaries(db, emp_no):
    return db.execute("SELECT salary, from_date, to_date FROM hr.salaries WHERE emp_no = %s ORDER BY from_date",
                      (emp_no,)).fetchall()


def test_a_promotion_today_closes_the_old_title_and_shows_everywhere(client, hr, emp, title_restore):
    response = promote(client, hr)
    assert response.status_code == 201
    assert response.json()["previous"] == {"title": "Staff", "from_date": "1996-08-03", "to_date": TODAY.isoformat()}
    assert titles(title_restore, 10002) == [("Staff", date(1996, 8, 3), TODAY), ("Senior Staff", TODAY, CURRENT)]
    assert client.get("/employees/10002", headers=emp).json()["title"] == "Senior Staff"
    found = client.get("/employees", params={"title": "senior staff"}, headers=emp).json()["items"]
    assert 10002 in {r["emp_no"] for r in found}
    by_title = {t["title"]: t["headcount"] for t in client.get("/hr/dashboard", headers=hr).json()["by_title"]}
    assert by_title["Senior Staff"] == 1 and by_title["Staff"] == 1


def test_a_scheduled_promotion_only_shows_from_its_start_date(client, hr, emp, title_restore):
    later = TODAY + timedelta(days=30)
    assert promote(client, hr, effective=later).status_code == 201
    # the directory, search and department lists still show the title in effect today
    assert client.get("/employees/10002", headers=emp).json()["title"] == "Staff"
    assert 10002 not in {r["emp_no"] for r in client.get("/employees", params={"title": "senior staff"},
                                                         headers=emp).json()["items"]}
    staff = client.get("/departments/d001/employees", headers=emp).json()
    assert {r["emp_no"]: r["title"] for r in staff}[10002] == "Staff"
    status = client.get("/hr/employees/10002/title-change", headers=hr).json()
    assert status["can_change"] is False and "already pending" in status["reason"]
    assert status["current"]["title"] == "Staff"
    assert status["pending"] == {"title": "Senior Staff", "from_date": later.isoformat(), "to_date": "9999-01-01"}
    before = titles(title_restore, 10002)
    response = promote(client, hr, title="Technique Leader", effective=later + timedelta(days=5))
    assert response.status_code == 409 and "already pending" in response.json()["detail"]
    assert titles(title_restore, 10002) == before


def test_a_promotion_with_a_raise_saves_both(client, hr, title_restore, salary_restore):
    response = promote(client, hr, salary=80000)
    assert response.status_code == 201
    assert response.json()["salary"] == {"salary": 80000, "previous": 72527}
    assert titles(title_restore, 10002)[-1] == ("Senior Staff", TODAY, CURRENT)
    assert salaries(salary_restore, 10002)[-1] == (80000, TODAY, CURRENT)


@pytest.mark.parametrize("salary,status", [(72527, 422), (0, 422)])   # same as current; below the minimum
def test_if_the_raise_is_refused_the_promotion_is_not_saved_either(client, hr, title_restore, salary_restore,
                                                                   salary, status):
    before_titles, before_salaries = titles(title_restore, 10002), salaries(salary_restore, 10002)
    assert promote(client, hr, salary=salary).status_code == status
    assert titles(title_restore, 10002) == before_titles and salaries(salary_restore, 10002) == before_salaries


def test_a_pending_salary_change_blocks_a_promotion_with_a_raise(client, hr, title_restore):
    later = (TODAY + timedelta(days=20)).isoformat()
    assert client.post("/hr/employees/10002/salaries", headers=hr,
                       json={"salary": 75000, "effective_date": later}).status_code == 201
    before = titles(title_restore, 10002)
    response = promote(client, hr, salary=80000)
    assert response.status_code == 409 and "salary change is already pending" in response.json()["detail"]
    assert titles(title_restore, 10002) == before
    assert promote(client, hr).status_code == 201            # a promotion without a raise is still fine


def test_status_for_someone_who_can_be_promoted(client, hr):
    status = client.get("/hr/employees/10003/title-change", headers=hr).json()
    assert (status["can_change"], status["reason"], status["pending"]) == (True, None, None)
    assert status["current"] == {"title": "Senior Engineer", "from_date": "1995-12-03", "to_date": "9999-01-01"}
    assert "Senior Engineer" not in status["titles"] and "Manager" not in status["titles"]
    assert (status["earliest_date"], status["latest_date"]) == (TODAY.isoformat(), (TODAY + timedelta(days=366)).isoformat())


def test_another_hr_admin_or_yourself_cannot_be_promoted(client, hr, title_restore):
    response = promote(client, hr, emp_no=10004, title="Senior Engineer")
    assert response.status_code == 403 and "another HR admin" in response.json()["detail"]
    me = bearer(make_token("it.hr.self", ["hr_admin"], emp_no=10002))
    response = promote(client, me)
    assert response.status_code == 403 and "your own title" in response.json()["detail"]
    assert titles(title_restore, 10002)[-1][0] == "Staff"


def test_a_refused_promotion_is_audited(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    assert promote(client, bearer(make_token(name, ["hr_admin"])), emp_no=10004, title="Senior Engineer").status_code == 403
    (row,) = client.get("/audit", params={"username": name, "action": "denied"}, headers=hr).json()["items"]
    assert (row["resource"], row["detail"]) == ("employees/10004/titles", {"method": "POST", "reason": "target is an HR admin"})


def test_a_promotion_is_audited_without_amounts(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    assert promote(client, bearer(make_token(name, ["hr_admin"])), salary=81234).status_code == 201
    (row,) = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert (row["action"], row["resource"]) == ("update", "employees/10002/titles")
    assert row["detail"] == {"effective_date": TODAY.isoformat(), "title": "Senior Staff", "with_salary": True}
    assert "81234" not in str(row) and "72527" not in str(row)


def test_ldap_down_means_no_promotions(client, hr, fake_ldap, title_restore):
    fake_ldap.down = True
    assert promote(client, hr).status_code == 503
    assert client.get("/hr/employees/10002/title-change", headers=hr).status_code == 503
    assert titles(title_restore, 10002)[-1][0] == "Staff"


@pytest.mark.parametrize("who", ["mgr", "emp"])
def test_only_hr_admin_can_promote(client, request, title_restore, who):
    assert promote(client, request.getfixturevalue(who)).status_code == 403
    assert client.get("/hr/employees/10002/title-change", headers=request.getfixturevalue(who)).status_code == 403
    assert titles(title_restore, 10002)[-1][0] == "Staff"


def test_promoting_needs_a_login(client):
    assert client.post("/hr/employees/10002/titles", json={"title": "Staff", "effective_date": "2030-01-01"}).status_code == 401


@pytest.mark.parametrize("body,field", [
    ({"title": "Manager"}, "title"),                                         # needs a department-manager record
    ({"title": "Staff"}, "title"),                                           # the current title
    ({"title": "CEO"}, "title"),
    ({"effective_date": (TODAY - timedelta(days=1)).isoformat()}, "effective_date"),
    ({"effective_date": (TODAY + timedelta(days=367)).isoformat()}, "effective_date"),
    ({"salary": 1_000_001}, "salary"),
    ({"to_date": "2000-01-01"}, "to_date"),
])
def test_invalid_promotions_are_rejected_and_write_nothing(client, hr, title_restore, body, field):
    before = titles(title_restore, 10002)
    response = client.post("/hr/employees/10002/titles", headers=hr,
                           json={"title": "Senior Staff", "effective_date": TODAY.isoformat(), **body})
    assert response.status_code == 422
    assert field in {err["loc"][-1] for err in response.json()["detail"]}
    assert titles(title_restore, 10002) == before


def test_unknown_employee(client, hr):
    assert promote(client, hr, emp_no=99999999).status_code == 404
    assert client.get("/hr/employees/99999999/title-change", headers=hr).status_code == 404


def test_salary_change_messages_are_unchanged(client, hr):
    """The salary endpoints now share code with title changes; their messages must stay the same."""
    assert "another HR admin" in client.post("/hr/employees/10004/salaries", headers=hr,
                                             json={"salary": 90000, "effective_date": TODAY.isoformat()}).json()["detail"]
    assert client.get("/hr/employees/10004/salary-change", headers=hr).json()["reason"] == \
        "HR admins cannot change the salary of another HR admin."
