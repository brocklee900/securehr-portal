"""SLO reporting and alert delivery authorization, using fake monitoring services (never real Discord)."""
from datetime import datetime, timedelta, timezone
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app import auth, monitoring
from app.auth import User, current_user
from app.main import app

ADMIN = User("admin-id", "alice", "hr_admin", None)
END = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=5)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "_audit_denied", lambda *args: None)
    monkeypatch.setattr(monitoring, "_next_test_at", 0)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("method,path", [("GET", "/monitoring/search-history"), ("POST", "/monitoring/test-alert")])
@pytest.mark.parametrize("role,expected", [(None, 401), ("employee", 403), ("manager", 403)])
def test_monitoring_requires_admin_before_contacting_upstream(client, monkeypatch, method, path, role, expected):
    if role:
        app.dependency_overrides[current_user] = lambda: User("id", "user", role, None)
    monkeypatch.setattr(monitoring, "request_json", lambda *a, **k: pytest.fail("unauthorized upstream request"))
    assert client.request(method, path).status_code == expected


def fake_prometheus(monkeypatch, values, *, empty=False):
    requests = []

    def request(base, path):
        parsed = urlparse(path)
        params = parse_qs(parsed.query)
        requests.append((parsed.path, params))
        matrix = parsed.path.endswith("query_range")
        if matrix:
            timestamps = range(int(params["start"][0]), int(params["end"][0]) + 1, int(params["step"][0]))
        else:
            timestamps = [int(params["time"][0])]
        result = []
        if not empty:
            for name, value in values.items():
                samples = [[timestamp, str(value)] for timestamp in timestamps]
                result.append({"metric": {"report": name}, **({"values": samples} if matrix else {"value": samples[0]})})
        return {"status": "success", "data": {"resultType": "matrix" if matrix else "vector", "result": result}}

    monkeypatch.setattr(monitoring, "request_json", request)
    return requests


@pytest.mark.parametrize("period,points,step", [("1h", 12, 300), ("24h", 96, 900), ("7d", 84, 7200), ("30d", 120, 21600)])
def test_admin_history_is_bounded_and_uses_full_period_summary(client, monkeypatch, period, points, step):
    app.dependency_overrides[current_user] = lambda: ADMIN
    requests = fake_prometheus(monkeypatch, {"total": 1000, "good": 997, "server_errors": 1, "telemetry": 1})
    response = client.get("/monitoring/search-history", params={"period": period, "end": END.isoformat()})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert len(data["points"]) == points and data["step_seconds"] == step
    assert data["points"][-1]["at"] == END.isoformat()
    assert data["summary"]["total"] == 1000  # not the sum of the graph's buckets
    assert data["summary"]["bad"] == 3
    assert data["summary"]["slow"] == 2  # slow 5xx is not double counted
    assert data["summary"]["status"] == "below_target"
    assert data["summary"]["error_budget_remaining_ratio"] == pytest.approx(-2)
    assert requests[0][0] == "/api/v1/query_range" and requests[1][0] == "/api/v1/query"


@pytest.mark.parametrize("values,status", [
    ({"total": 0, "good": 0, "server_errors": 0, "telemetry": 1}, "no_traffic"),
    ({"total": 1000, "good": 999, "server_errors": 1, "telemetry": 1}, "met"),
    ({"total": 100, "good": 0, "server_errors": 100, "telemetry": 1}, "below_target"),
    ({"total": 100, "good": 100, "server_errors": 0, "telemetry": 0}, "unknown"),
    ({"total": "NaN", "good": "NaN", "server_errors": "+Inf", "telemetry": 1}, "unknown"),
    ({"total": 100, "good": 100, "server_errors": 0}, "unknown"),
])
def test_no_traffic_nonfinite_and_telemetry_gaps_are_not_success(monkeypatch, values, status):
    fake_prometheus(monkeypatch, values)
    report = monitoring.history("1h", END)
    assert report["summary"]["status"] == status
    assert all(point["status"] == status for point in report["points"])
    if status in ("unknown", "no_traffic"):
        assert report["summary"]["good_ratio"] is None
        assert report["summary"]["error_budget_remaining_ratio"] is None
    json.dumps(report, allow_nan=False)


def test_empty_history_keeps_every_bucket_unknown(monkeypatch):
    fake_prometheus(monkeypatch, {}, empty=True)
    report = monitoring.history("24h", END)
    assert len(report["points"]) == 96
    assert report["summary"]["status"] == "unknown"
    assert all(point["total"] is None and point["status"] == "unknown" for point in report["points"])


@pytest.mark.parametrize("params", [
    {"period": "2y"}, {"end": "2026-01-01"}, {"end": "not-a-date"},
    {"end": (END + timedelta(days=2)).isoformat()}, {"end": (END - timedelta(days=36)).isoformat()},
    {"period": "30d", "end": (END - timedelta(days=6)).isoformat()},
])
def test_invalid_or_out_of_retention_period_rejected(client, monkeypatch, params):
    app.dependency_overrides[current_user] = lambda: ADMIN
    monkeypatch.setattr(monitoring, "request_json", lambda *a, **k: pytest.fail("invalid range queried"))
    assert client.get("/monitoring/search-history", params=params).status_code == 422


@pytest.mark.parametrize("body", [None, {"status": "error"},
    {"status": "success", "data": {"resultType": "matrix", "result": []}, "warnings": ["partial"]},
    {"status": "success", "data": {"resultType": "matrix", "result": [{"bad": "shape"}]}},
])
def test_invalid_monitoring_responses_fail_cleanly(client, monkeypatch, body):
    app.dependency_overrides[current_user] = lambda: ADMIN
    monkeypatch.setattr(monitoring, "request_json", lambda *a, **k: body)
    assert client.get("/monitoring/search-history").status_code == 503


def test_network_errors_do_not_expose_upstream_secrets(monkeypatch):
    def fail(*args, **kwargs):
        raise URLError("secret-url-and-token")

    monkeypatch.setattr(monitoring, "urlopen", fail)
    with pytest.raises(HTTPException) as error:
        monitoring.request_json("http://monitoring", "/api/v1/query")
    assert error.value.status_code == 503
    assert "secret" not in error.value.detail


def test_test_alert_uses_configured_receiver_expires_and_is_rate_limited(client, monkeypatch):
    app.dependency_overrides[current_user] = lambda: ADMIN
    calls = []

    def request(base, path, *, payload=None):
        calls.append((path, payload))
        return [{"name": "discord-oncall"}] if path.endswith("receivers") else None

    monkeypatch.setattr(monitoring, "request_json", request)
    response = client.post("/monitoring/test-alert")
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    alert, = calls[1][1]
    assert calls[1][0] == "/api/v2/alerts"
    assert alert["labels"]["alertname"].startswith("SecureHRDiscordTest_")
    assert alert["labels"]["severity"] == "page"
    assert "TEST" in alert["annotations"]["summary"]
    assert datetime.fromisoformat(alert["endsAt"]) - datetime.fromisoformat(alert["startsAt"]) == timedelta(minutes=1)
    second = client.post("/monitoring/test-alert")
    assert second.status_code == 429 and int(second.headers["retry-after"]) > 0
    assert len(calls) == 2


def test_local_only_receiver_cannot_claim_discord_test_was_sent(client, monkeypatch):
    app.dependency_overrides[current_user] = lambda: ADMIN
    calls = []

    def request(base, path, **kwargs):
        calls.append(path)
        return [{"name": "local-only"}]

    monkeypatch.setattr(monitoring, "request_json", request)
    response = client.post("/monitoring/test-alert")
    assert response.status_code == 503 and "not configured" in response.json()["detail"]
    assert calls == ["/api/v2/receivers"]


def test_failed_test_alert_does_not_start_cooldown(client, monkeypatch):
    app.dependency_overrides[current_user] = lambda: ADMIN

    def request(base, path, **kwargs):
        if path.endswith("receivers"):
            return [{"name": "discord-oncall"}]
        raise HTTPException(503, "unavailable")

    monkeypatch.setattr(monitoring, "request_json", request)
    assert client.post("/monitoring/test-alert").status_code == 503
    assert monitoring._next_test_at == 0
