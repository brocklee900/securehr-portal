"""Offboarding: POST /hr/employees/{n}/offboarding and GET .../offboarding (HR only), plus the sign-in block.
Seed: 10002 is Marketing staff (carol's token, the `emp` fixture, uses 10002); 110039 manages Marketing;
10004 plays an HR admin (fake LDAP)."""
import uuid
from datetime import date, timedelta

import pytest
from helpers import bearer, make_token

pytestmark = pytest.mark.usefixtures("offboarding_restore")

TODAY = date.today()
CURRENT = date(9999, 1, 1)


def offboard(client, headers, emp_no=10002, leave=TODAY, reason="resignation", **extra):
    return client.post(f"/hr/employees/{emp_no}/offboarding", headers=headers,
                       json={"leave_date": leave.isoformat(), "reason": reason, **extra})


def open_rows(db, emp_no):
    return {t: db.execute(f"SELECT count(*) FROM hr.{t} WHERE emp_no = %s AND to_date > CURRENT_DATE", (emp_no,)).fetchone()[0]
            for t in ("dept_emp", "titles", "salaries")}


def test_offboarding_today_ends_everything_and_closes_the_portal(client, hr, emp, offboarding_restore):
    response = offboard(client, hr)
    assert response.status_code == 201
    body = response.json()
    assert (body["leave_date"], body["reason"], body["ended"]) == (TODAY.isoformat(), "resignation",
                                                                  ["department", "title", "salary"])
    assert "user10002" in body["checklist"][0]
    for table in ("dept_emp", "titles", "salaries"):
        last = offboarding_restore.execute(f"SELECT to_date FROM hr.{table} WHERE emp_no = 10002 "
                                           "ORDER BY from_date DESC LIMIT 1").fetchone()[0]
        assert last == TODAY
    # the employee's own sign-in no longer works
    response = client.get("/employees", headers=emp)
    assert response.status_code == 403 and "employment has ended" in response.json()["detail"]
    assert client.get("/me/profile", headers=emp).status_code == 403
    # the directory lists current employees by default; former ones on request
    assert 10002 not in {r["emp_no"] for r in client.get("/employees", headers=hr).json()["items"]}
    everyone = client.get("/employees", params={"include_former": True}, headers=hr).json()["items"]
    assert {r["emp_no"]: r["dept_name"] for r in everyone}[10002] is None
    headcount = {d["dept_no"]: d["headcount"] for d in client.get("/departments", headers=hr).json()}
    assert headcount["d001"] == 3
    status = client.get("/hr/employees/10002/offboarding", headers=hr).json()
    assert status["departure"]["leave_date"] == TODAY.isoformat() and status["can_offboard"] is False


def test_a_refused_sign_in_after_leaving_is_audited(client, hr):
    assert offboard(client, hr).status_code == 201
    name = f"it.leaver.{uuid.uuid4().hex[:8]}"
    assert client.get("/departments", headers=bearer(make_token(name, ["employee"], emp_no=10002))).status_code == 403
    (row,) = client.get("/audit", params={"username": name, "action": "denied"}, headers=hr).json()["items"]
    assert row["detail"]["reason"] == "employment ended"


def test_a_scheduled_departure_changes_nothing_until_the_leaving_date(client, hr, emp, offboarding_restore):
    later = TODAY + timedelta(days=14)
    assert offboard(client, hr, leave=later, reason="retirement").status_code == 201
    assert open_rows(offboarding_restore, 10002) == {"dept_emp": 1, "titles": 1, "salaries": 1}   # until `later`
    assert client.get("/employees", headers=emp).status_code == 200                               # can still sign in
    assert client.get("/employees/10002", headers=emp).json()["dept_name"] == "Marketing"
    status = client.get("/hr/employees/10002/offboarding", headers=hr).json()
    assert (status["departure"]["leave_date"], status["departure"]["reason"]) == (later.isoformat(), "retirement")
    response = offboard(client, hr)
    assert response.status_code == 409 and "already recorded" in response.json()["detail"]


def test_scheduled_changes_are_refused_once_a_departure_is_recorded(client, hr):
    later = TODAY + timedelta(days=14)
    assert offboard(client, hr, leave=later).status_code == 201
    # the open rows end on the leaving date, so there is nothing current left to change from
    response = client.post("/hr/employees/10002/salaries", headers=hr,
                           json={"salary": 90000, "effective_date": (later + timedelta(days=1)).isoformat()})
    assert response.status_code == 409


def test_a_current_department_manager_cannot_be_offboarded(client, hr, offboarding_restore):
    response = offboard(client, hr, emp_no=110039)
    assert response.status_code == 409 and "manages Marketing" in response.json()["detail"]
    assert open_rows(offboarding_restore, 110039)["dept_emp"] == 1
    assert client.get("/hr/employees/110039/offboarding", headers=hr).json()["can_offboard"] is False


def test_offboarding_is_refused_while_a_change_is_pending(client, hr, offboarding_restore):
    later = (TODAY + timedelta(days=10)).isoformat()
    assert client.post("/hr/employees/10001/salaries", headers=hr,
                       json={"salary": 99000, "effective_date": later}).status_code == 201
    response = offboard(client, hr, emp_no=10001, leave=TODAY + timedelta(days=30))
    assert response.status_code == 409 and "salary change scheduled" in response.json()["detail"]
    status = client.get("/hr/employees/10001/offboarding", headers=hr).json()
    assert status["can_offboard"] is False and "pending" in status["reason"]


def test_another_hr_admin_or_yourself_cannot_be_offboarded(client, hr, offboarding_restore):
    assert offboard(client, hr, emp_no=10004).status_code == 403
    assert offboard(client, bearer(make_token("it.hr.self", ["hr_admin"], emp_no=10002))).status_code == 403
    assert open_rows(offboarding_restore, 10002)["dept_emp"] == 1


def test_offboarding_is_audited_with_the_reason(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    assert offboard(client, bearer(make_token(name, ["hr_admin"])), reason="end_of_contract").status_code == 201
    (row,) = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert (row["action"], row["resource"]) == ("offboard", "employees/10002/offboarding")
    assert row["detail"] == {"leave_date": TODAY.isoformat(), "reason": "end_of_contract",
                             "ended": ["department", "title", "salary"]}


def test_status_for_someone_who_can_be_offboarded(client, hr):
    status = client.get("/hr/employees/10002/offboarding", headers=hr).json()
    assert (status["can_offboard"], status["reason"], status["departure"]) == (True, None, None)
    assert set(status["reasons"]) == {"resignation", "retirement", "end_of_contract", "dismissal", "other"}
    assert status["earliest_date"] == TODAY.isoformat()


def test_ldap_down_means_no_offboarding(client, hr, fake_ldap, offboarding_restore):
    fake_ldap.down = True
    assert offboard(client, hr).status_code == 503
    assert open_rows(offboarding_restore, 10002)["dept_emp"] == 1


@pytest.mark.parametrize("who", ["mgr", "emp"])
def test_only_hr_admin_can_offboard(client, request, offboarding_restore, who):
    assert offboard(client, request.getfixturevalue(who)).status_code == 403
    assert client.get("/hr/employees/10002/offboarding", headers=request.getfixturevalue(who)).status_code == 403
    assert open_rows(offboarding_restore, 10002)["dept_emp"] == 1


def test_offboarding_needs_a_login(client):
    assert client.post("/hr/employees/10002/offboarding", json={"leave_date": "2030-01-01", "reason": "other"}).status_code == 401


@pytest.mark.parametrize("body,field", [
    ({"reason": "fired for cause"}, "reason"),                                   # fixed list only
    ({"leave_date": (TODAY - timedelta(days=1)).isoformat()}, "leave_date"),
    ({"leave_date": (TODAY + timedelta(days=367)).isoformat()}, "leave_date"),
    ({"notes": "free text"}, "notes"),
])
def test_invalid_requests_are_rejected_and_change_nothing(client, hr, offboarding_restore, body, field):
    response = client.post("/hr/employees/10002/offboarding", headers=hr,
                           json={"leave_date": TODAY.isoformat(), "reason": "resignation", **body})
    assert response.status_code == 422
    assert field in {err["loc"][-1] for err in response.json()["detail"]}
    assert open_rows(offboarding_restore, 10002) == {"dept_emp": 1, "titles": 1, "salaries": 1}


def test_unknown_employee(client, hr):
    assert offboard(client, hr, emp_no=99999999).status_code == 404
    assert client.get("/hr/employees/99999999/offboarding", headers=hr).status_code == 404


def test_sign_in_keeps_working_if_the_offboarding_rule_is_not_applied_yet(client, emp, offboarding_restore):
    """Mid-upgrade (code deployed, 10_hr_offboarding.sql not yet applied) the portal must not lock everyone out."""
    offboarding_restore.execute("ALTER FUNCTION app.has_left(int) RENAME TO has_left_hidden")
    try:
        assert client.get("/employees", headers=emp).status_code == 200
    finally:
        offboarding_restore.execute("ALTER FUNCTION app.has_left_hidden(int) RENAME TO has_left")
