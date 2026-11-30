"""Bounded SLO queries and test notifications; monitoring secrets stay in Alertmanager."""
from datetime import datetime, timedelta, timezone
import json
import logging
import math
from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from fastapi import HTTPException

from .auth import User
from .config import settings

log = logging.getLogger("securehr.audit")
TARGET = 0.999
SCRAPE_SECONDS = 15  # monitoring/prometheus/prometheus.yml
PERIODS = {"1h": (3600, 300), "24h": (86400, 900), "7d": (604800, 7200), "30d": (2592000, 21600)}
_test_lock = Lock()
_next_test_at = 0.0


def request_json(base: str, path: str, *, payload=None):
    request = Request(base.rstrip("/") + path, headers={"Accept": "application/json"})
    if payload is not None:
        request.data = json.dumps(payload).encode()
        request.add_header("Content-Type", "application/json")
        request.method = "POST"
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read()
            return json.loads(body) if body else None
    except (URLError, OSError, ValueError) as exc:
        # Upstream responses/configuration can contain secrets: never echo their bodies or URLs.
        raise HTTPException(503, "Monitoring service unavailable. Check that the monitoring services are running.") from exc


def report_query(seconds: int) -> str:
    """Same good/total definition as the SLO rules; disjoint failures avoid double counting slow 5xx."""
    window = f"{seconds}s"
    total = f'sum(increase(securehr_search_http_response_count_total{{job="nginx-search"}}[{window}]))'
    good = (f'sum(increase(securehr_search_http_response_time_seconds_hist_bucket'
            f'{{job="nginx-search",status=~"[1-4]..",le="0.5"}}[{window}])) or (0 * ({total}))')
    errors = (f'sum(increase(securehr_search_http_response_count_total'
              f'{{job="nginx-search",status=~"5.."}}[{window}])) or (0 * ({total}))')
    # One scrape of timing tolerance; outages, missing history and parse errors make the result unknown.
    samples = max(2, seconds // SCRAPE_SECONDS - 1)
    telemetry = (
        f'min(min_over_time(up{{job="nginx-search"}}[{window}]))'
        f' * (min(count_over_time(up{{job="nginx-search"}}[{window}])) >= bool {samples})'
        f' * (sum(increase(securehr_search_parse_errors_total{{job="nginx-search"}}[{window}])) == bool 0)'
    )
    return " or ".join(
        f'label_replace(({expr}), "report", "{name}", "", "")'
        for name, expr in {"total": total, "good": good, "server_errors": errors, "telemetry": telemetry}.items()
    )


def query_prometheus(path: str, params: dict, result_type: str) -> list:
    body = request_json(settings.prometheus_url, path + "?" + urlencode({**params, "timeout": "8s"}))
    if (not isinstance(body, dict) or body.get("status") != "success"
            or not isinstance(body.get("data"), dict)
            or body["data"].get("resultType") != result_type
            or not isinstance(body["data"].get("result"), list) or body.get("warnings")):
        raise HTTPException(503, "Search monitoring returned incomplete data. Try again after checking Prometheus.")
    return body["data"]["result"]


def finite(value) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def measurements(values: dict) -> dict:
    total, good, errors = (values.get(key) for key in ("total", "good", "server_errors"))
    result = {"total": total, "good": None, "bad": None, "server_errors": None,
              "slow": None, "good_ratio": None, "error_budget_remaining_ratio": None, "status": "unknown"}
    if values.get("telemetry") != 1 or any(v is None or v < 0 for v in (total, good, errors)):
        return result
    # Independent counter series can have slightly different extrapolation at their first/last samples.
    good = min(good, total)
    bad = total - good
    errors = min(errors, bad)
    result.update(good=good, bad=bad, server_errors=errors, slow=bad - errors)
    if total == 0:
        result["status"] = "no_traffic"
    else:
        ratio = good / total
        result.update(good_ratio=ratio, error_budget_remaining_ratio=1 - (1 - ratio) / (1 - TARGET),
                      status="met" if ratio >= TARGET else "below_target")
    return result


def history(period: str, end: datetime | None) -> dict:
    seconds, step = PERIODS[period]
    now = datetime.now(timezone.utc)
    end = end or now
    if end.tzinfo is None:
        raise HTTPException(422, "The end time must include a timezone.")
    end = end.astimezone(timezone.utc).replace(microsecond=0)
    start = end - timedelta(seconds=seconds)
    if end > now or start < now - timedelta(days=35):
        raise HTTPException(422, "Choose a past period within the 35-day monitoring retention window.")
    series = query_prometheus("/api/v1/query_range", {
        "query": report_query(step), "start": int(start.timestamp()) + step,
        "end": int(end.timestamp()), "step": step,
    }, "matrix")
    buckets: dict[int, dict] = {}
    try:
        for row in series:
            name = row["metric"]["report"]
            for timestamp, value in row["values"]:
                buckets.setdefault(int(timestamp), {})[name] = finite(value)
        # Evaluate the full interval directly, rather than adding extrapolated bucket counts or averaging ratios.
        summary_data = query_prometheus("/api/v1/query", {
            "query": report_query(seconds), "time": int(end.timestamp()),
        }, "vector")
        summary = measurements({row["metric"]["report"]: finite(row["value"][1]) for row in summary_data})
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise HTTPException(503, "Search monitoring returned invalid data.") from exc
    points = []
    for timestamp in range(int(start.timestamp()) + step, int(end.timestamp()) + 1, step):
        points.append({"at": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
                       **measurements(buckets.get(timestamp, {}))})
    return {"period": period, "start": start.isoformat(), "end": end.isoformat(), "step_seconds": step,
            "target": TARGET, "summary": summary, "points": points}


def send_test_alert(user: User) -> dict:
    global _next_test_at
    with _test_lock:
        remaining = math.ceil(_next_test_at - monotonic())
        if remaining > 0:
            raise HTTPException(429, f"Wait {remaining} seconds before sending another test alert.",
                                headers={"Retry-After": str(remaining)})
        receivers = request_json(settings.alertmanager_url, "/api/v2/receivers")
        if not isinstance(receivers, list) or not any(
            isinstance(receiver, dict) and receiver.get("name") == "discord-oncall" for receiver in receivers
        ):
            raise HTTPException(503, "Discord is not configured. Enable the discord-oncall receiver using the monitoring setup.")
        now = datetime.now(timezone.utc)
        # Each manual test gets a fresh group, so Alertmanager's repeat/group interval cannot swallow a retry.
        alert_id = uuid4().hex[:12]
        request_json(settings.alertmanager_url, "/api/v2/alerts", payload=[{
            "labels": {"alertname": f"SecureHRDiscordTest_{alert_id}", "service": "securehr", "severity": "page"},
            "annotations": {
                "summary": "TEST: SecureHR on-call notification",
                "description": "Admin-requested delivery check only; no search incident. Expires in one minute.",
                "first_step": "Inspect Nginx upstream logs and PostgreSQL query latency.",
                "runbook": "docs/MONITORING.md#incident-runbook",
            },
            "startsAt": now.isoformat(), "endsAt": (now + timedelta(minutes=1)).isoformat(),
        }])
        _next_test_at = monotonic() + 60
    log.info("Discord test alert accepted: user=%s alert_id=%s", user.username, alert_id)
    return {"status": "accepted", "message": "Test accepted by Alertmanager. Check Discord for delivery and the on-call mention.",
            "cooldown_seconds": 60}
