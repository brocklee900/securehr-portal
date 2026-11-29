"""Department transfers: POST /hr/employees/{n}/departments and GET /hr/employees/{n}/transfer (HR only).
Seed: Marketing d001 = 10001 10002 110022 110039 (110039 manages it); Finance d002 = 10003 10004 10005 110114
(110114 manages it; 10005 left Marketing for Finance in 1990); 10004 plays an HR admin (fake LDAP)."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

pytestmark = pytest.mark.usefixtures("dept_restore")

TODAY = date.today()
CURRENT = date(9999, 1, 1)
FINANCE_MGR = bearer(make_token("it.dana", ["manager"], emp_no=110114))


def move(client, headers, emp_no=10002, dept_no="d002", effective=TODAY, **extra):
    return client.post(f"/hr/employees/{emp_no}/departments", headers=headers,
                       json={"dept_no": dept_no, "effective_date": effective.isoformat(), **extra})


def memberships(db, emp_no):
    return db.execute("SELECT dept_no, from_date, to_date FROM hr.dept_emp WHERE emp_no = %s ORDER BY from_date",
                      (emp_no,)).fetchall()


def test_a_transfer_today_moves_the_employee_everywhere(client, hr, emp, mgr, dept_restore):
    response = move(client, hr)
    assert response.status_code == 201
    assert response.json()["previous"]["dept_name"] == "Marketing" and response.json()["dept_name"] == "Finance"
    assert memberships(dept_restore, 10002) == [("d001", date(1996, 8, 3), TODAY), ("d002", TODAY, CURRENT)]
    assert client.get("/employees/10002", headers=emp).json()["dept_name"] == "Finance"
    in_finance = {r["emp_no"] for r in client.get("/employees", params={"dept_no": "d002"}, headers=emp).json()["items"]}
    in_marketing = {r["emp_no"] for r in client.get("/employees", params={"dept_no": "d001"}, headers=emp).json()["items"]}
    assert 10002 in in_finance and 10002 not in in_marketing
    headcount = {d["dept_no"]: d["headcount"] for d in client.get("/departments", headers=emp).json()}
    assert (headcount["d001"], headcount["d002"]) == (3, 5)
    # salary visibility follows the department: the new manager sees it, the old one no longer does
    assert client.get("/employees/10002/salaries", headers=FINANCE_MGR).status_code == 200
    assert client.get("/employees/10002/salaries", headers=mgr).status_code == 404
    assert client.get("/manager/dashboard", headers=FINANCE_MGR).json()["headcount"] == 5


def test_a_scheduled_transfer_changes_nothing_until_its_start_date(client, hr, emp, mgr, dept_restore):
    later = TODAY + timedelta(days=30)
    assert move(client, hr, effective=later).status_code == 201
    assert client.get("/employees/10002", headers=emp).json()["dept_name"] == "Marketing"
    staff = {r["emp_no"] for r in client.get("/departments/d001/employees", headers=emp).json()}
    assert 10002 in staff
    assert client.get("/employees/10002/salaries", headers=mgr).status_code == 200            # still Marketing's
    assert client.get("/employees/10002/salaries", headers=FINANCE_MGR).status_code == 404    # not Finance's yet
    status = client.get("/hr/employees/10002/transfer", headers=hr).json()
    assert status["can_change"] is False and "already pending" in status["reason"]
    assert status["current"]["dept_name"] == "Marketing"
    assert (status["pending"]["dept_no"], status["pending"]["from_date"]) == ("d002", later.isoformat())
    before = memberships(dept_restore, 10002)
    response = move(client, hr, dept_no="d003", effective=later + timedelta(days=5))
    assert response.status_code == 409 and "already pending" in response.json()["detail"]
    assert memberships(dept_restore, 10002) == before


def test_moving_back_to_a_former_department_works(client, hr, dept_restore):
    """10005 left Marketing in 1990; a second Marketing membership needs the widened key from 09."""
    assert move(client, hr, emp_no=10005, dept_no="d001").status_code == 201
    assert [m[0] for m in memberships(dept_restore, 10005)] == ["d001", "d002", "d001"]


def test_a_current_department_manager_cannot_be_moved(client, hr, dept_restore):
    before = memberships(dept_restore, 110039)
    response = move(client, hr, emp_no=110039)
    assert response.status_code == 409 and "manages Marketing" in response.json()["detail"]
    status = client.get("/hr/employees/110039/transfer", headers=hr).json()
    assert status["can_change"] is False and "manages Marketing" in status["reason"]
    assert memberships(dept_restore, 110039) == before


def test_a_former_manager_can_be_moved(client, hr):
    assert move(client, hr, emp_no=110022).status_code == 201       # managed Marketing until 1991


def test_status_for_someone_who_can_be_moved(client, hr):
    status = client.get("/hr/employees/10002/transfer", headers=hr).json()
    assert (status["can_change"], status["reason"], status["pending"]) == (True, None, None)
    assert status["current"] == {"dept_no": "d001", "dept_name": "Marketing", "from_date": "1996-08-03",
                                 "to_date": "9999-01-01"}
    assert [d["dept_no"] for d in status["departments"]] == ["d002", "d003"]     # by name, without the current one


def test_another_hr_admin_or_yourself_cannot_be_moved(client, hr, dept_restore):
    response = move(client, hr, emp_no=10004, dept_no="d001")
    assert response.status_code == 403 and "another HR admin" in response.json()["detail"]
    response = move(client, bearer(make_token("it.hr.self", ["hr_admin"], emp_no=10002)))
    assert response.status_code == 403 and "your own department" in response.json()["detail"]
    assert memberships(dept_restore, 10002)[-1][0] == "d001"


def test_transfers_and_refusals_are_audited(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["hr_admin"]))
    assert move(client, me).status_code == 201
    assert move(client, me, emp_no=10004, dept_no="d001").status_code == 403
    rows = {r["action"]: r for r in client.get("/audit", params={"username": name}, headers=hr).json()["items"]}
    assert rows["update"]["resource"] == "employees/10002/departments"
    assert rows["update"]["detail"] == {"effective_date": TODAY.isoformat(), "from_dept": "d001", "to_dept": "d002"}
    assert rows["denied"]["detail"] == {"method": "POST", "reason": "target is an HR admin"}


def test_ldap_down_means_no_transfers(client, hr, fake_ldap, dept_restore):
    fake_ldap.down = True
    assert move(client, hr).status_code == 503
    assert memberships(dept_restore, 10002)[-1][0] == "d001"


@pytest.mark.parametrize("who", ["mgr", "emp"])
def test_only_hr_admin_can_transfer(client, request, dept_restore, who):
    assert move(client, request.getfixturevalue(who)).status_code == 403
    assert client.get("/hr/employees/10002/transfer", headers=request.getfixturevalue(who)).status_code == 403
    assert memberships(dept_restore, 10002)[-1][0] == "d001"


def test_transferring_needs_a_login(client):
    assert client.post("/hr/employees/10002/departments", json={"dept_no": "d002", "effective_date": "2030-01-01"}).status_code == 401


@pytest.mark.parametrize("body,field", [
    ({"dept_no": "d001"}, "dept_no"),                       # the current department
    ({"dept_no": "d009"}, "dept_no"),                       # well-formed but no such department
    ({"dept_no": "x01"}, "dept_no"),
    ({"effective_date": (TODAY - timedelta(days=1)).isoformat()}, "effective_date"),
    ({"effective_date": (TODAY + timedelta(days=367)).isoformat()}, "effective_date"),
    ({"to_date": "2000-01-01"}, "to_date"),
])
def test_invalid_transfers_are_rejected_and_write_nothing(client, hr, dept_restore, body, field):
    before = memberships(dept_restore, 10002)
    response = client.post("/hr/employees/10002/departments", headers=hr,
                           json={"dept_no": "d002", "effective_date": TODAY.isoformat(), **body})
    assert response.status_code == 422
    assert field in {err["loc"][-1] for err in response.json()["detail"]}
    assert memberships(dept_restore, 10002) == before


def test_unknown_employee(client, hr):
    assert move(client, hr, emp_no=99999999).status_code == 404
    assert client.get("/hr/employees/99999999/transfer", headers=hr).status_code == 404
