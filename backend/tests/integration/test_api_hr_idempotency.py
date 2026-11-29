"""Idempotency keys for POST /hr/employees (db/post/11_idempotency.sql): a repeated request with the same key creates
the employee once. Needs ADMIN_DATABASE_URL (hire_cleanup) to remove the employees it creates."""
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import date

import psycopg
import pytest
from helpers import bearer, make_token

pytestmark = pytest.mark.usefixtures("hire_cleanup")

TODAY = date.today()


def body(**overrides):
    b = {"first_name": "Ada", "last_name": "Idempotent", "gender": "F", "birth_date": "1990-12-10",
         "hire_date": TODAY.isoformat(), "dept_no": "d001", "title": "Engineer", "salary": 85000}
    b.update(overrides)
    return b


def hire(client, headers, key=None, **overrides):
    h = dict(headers)
    if key is not None:
        h["Idempotency-Key"] = key
    return client.post("/hr/employees", json=body(**overrides), headers=h)


def hires_named(db, last_name="Idempotent"):
    return db.execute("SELECT count(*) FROM hr.employees WHERE last_name = %s", (last_name,)).fetchone()[0]


def new_key():
    return uuid.uuid4().hex


def test_the_same_key_twice_hires_once_and_replays_the_result(client, hr, hire_cleanup):
    key = new_key()
    first = hire(client, hr, key)
    second = hire(client, hr, key)
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.json() == first.json()
    assert second.headers.get("Idempotent-Replayed") == "true" and "Idempotent-Replayed" not in first.headers
    assert hires_named(hire_cleanup) == 1


def test_the_same_key_with_different_details_is_refused(client, hr, hire_cleanup):
    key = new_key()
    assert hire(client, hr, key).status_code == 201
    response = hire(client, hr, key, salary=90000)
    assert response.status_code == 422 and "different new employee" in response.json()["detail"]
    assert hires_named(hire_cleanup) == 1


def test_different_keys_are_different_hires(client, hr, hire_cleanup):
    assert hire(client, hr, new_key()).json()["emp_no"] != hire(client, hr, new_key()).json()["emp_no"]
    assert hires_named(hire_cleanup) == 2


def test_without_a_key_behaviour_is_unchanged(client, hr, hire_cleanup):
    assert hire(client, hr).status_code == 201 and hire(client, hr).status_code == 201
    assert hires_named(hire_cleanup) == 2


@pytest.mark.parametrize("key", ["short", "has spaces in it", "x" * 101, "semi;colon-key"])
def test_malformed_keys_are_rejected(client, hr, hire_cleanup, key):
    response = hire(client, hr, key)
    assert response.status_code == 422
    assert hires_named(hire_cleanup) == 0


def test_a_failed_request_does_not_use_up_the_key(client, hr, hire_cleanup):
    key = new_key()
    assert hire(client, hr, key, dept_no="d999").status_code == 422      # unknown department: nothing saved
    assert hire(client, hr, key).status_code == 201                      # corrected, same key: hires once
    assert hires_named(hire_cleanup) == 1


def test_keys_belong_to_one_hr_admin(client, hr, hire_cleanup):
    key = new_key()
    other = bearer(make_token(f"it.hr.{uuid.uuid4().hex[:8]}", ["hr_admin"]))
    assert hire(client, hr, key).json()["emp_no"] != hire(client, other, key).json()["emp_no"]
    assert hires_named(hire_cleanup) == 2


def test_a_replay_is_audited(client, hr):
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["hr_admin"]))
    key = new_key()
    n = hire(client, me, key).json()["emp_no"]
    hire(client, me, key)
    rows = client.get("/audit", params={"username": name}, headers=hr).json()["items"]
    assert sorted((r["action"], r["resource"]) for r in rows) == [("create", f"employees/{n}"), ("replay", f"employees/{n}")]


def test_losing_a_race_returns_the_winners_result_and_rolls_back_its_own_hire(client, hire_cleanup):
    """Deterministic race: an identical request's key row is inserted but not yet committed when the API request runs.
    The API hires, waits at its own key insert, fails once the other commits, rolls back, and replays the winner."""
    name = f"it.hr.{uuid.uuid4().hex[:8]}"
    me = bearer(make_token(name, ["hr_admin"]))
    winner = hire(client, me).json()["emp_no"]                 # the employee the "other" request created
    key = new_key()
    request_hash = hashlib.sha256(json.dumps(body(), sort_keys=True).encode()).hexdigest()
    other = psycopg.connect(os.environ["DATABASE_URL"])
    other.execute("SELECT set_config('app.role', 'hr_admin', true), set_config('app.username', %s, true)", (name,))
    other.execute("INSERT INTO app.idempotency_keys (username, endpoint, key, request_hash, emp_no) "
                  "VALUES (%s, 'POST /hr/employees', %s, %s, %s)", (name, key, request_hash, winner))
    result = {}
    worker = threading.Thread(target=lambda: result.update(r=hire(client, me, key)))
    worker.start()
    time.sleep(1.0)
    assert worker.is_alive()                                   # blocked on the uncommitted key row
    other.commit()
    other.close()
    worker.join(timeout=10)
    response = result["r"]
    assert response.status_code == 201 and response.json()["emp_no"] == winner
    assert response.headers.get("Idempotent-Replayed") == "true"
    assert hires_named(hire_cleanup) == 1                      # the losing request's hire was rolled back


def test_keys_are_private_and_cannot_be_changed(db_as):
    with db_as("hr_admin") as cur:
        cur.execute("SELECT set_config('app.username', 'it.someone', true)")
        cur.execute("INSERT INTO app.idempotency_keys (username, endpoint, key, request_hash, emp_no) "
                    "VALUES ('it.someone', 'POST /hr/employees', 'abcdefgh12', 'x', 10001)")
        cur.execute("SELECT set_config('app.username', 'it.other', true)")
        cur.execute("SELECT count(*) AS n FROM app.idempotency_keys")
        assert cur.fetchone()["n"] == 0                        # another HR admin sees nothing
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute("INSERT INTO app.idempotency_keys (username, endpoint, key, request_hash, emp_no) "
                        "VALUES ('it.someone', 'POST /hr/employees', 'zzzzzzzz12', 'x', 10001)")   # not as someone else


@pytest.mark.parametrize("sql", ["UPDATE app.idempotency_keys SET emp_no = 1", "DELETE FROM app.idempotency_keys"])
def test_keys_cannot_be_repointed_or_removed(db_as, sql):
    with db_as("hr_admin") as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        cur.execute(sql)


def test_only_hr_admins_can_store_keys(db_as):
    with db_as("manager", emp_no=110039) as cur, pytest.raises(psycopg.errors.InsufficientPrivilege):
        cur.execute("SELECT set_config('app.username', 'it.bob', true)")
        cur.execute("INSERT INTO app.idempotency_keys (username, endpoint, key, request_hash, emp_no) "
                    "VALUES ('it.bob', 'POST /hr/employees', 'abcdefgh12', 'x', 10001)")
