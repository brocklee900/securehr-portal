"""The dashboard's result cache: expiry, invalidation, and stale results never stored after an invalidation."""
from app import dashboard
from app.dashboard import DashboardCache


def test_a_stored_result_is_returned_until_it_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(dashboard, "monotonic", lambda: now[0])
    cache = DashboardCache(ttl=60)
    value, generation = cache.get()
    assert value is None
    cache.put({"headcount": 8}, generation)
    assert cache.get()[0] == {"headcount": 8}
    now[0] += 59.9
    assert cache.get()[0] == {"headcount": 8}
    now[0] += 0.2
    assert cache.get()[0] is None


def test_invalidate_clears_the_result():
    cache = DashboardCache()
    _, generation = cache.get()
    cache.put({"headcount": 8}, generation)
    cache.invalidate()
    assert cache.get()[0] is None


def test_a_query_that_started_before_a_change_cannot_store_its_stale_result():
    cache = DashboardCache()
    _, generation = cache.get()          # request A starts its query...
    cache.invalidate()                   # ...a hire commits meanwhile...
    cache.put({"headcount": 8}, generation)   # ...A finishes with pre-hire numbers
    assert cache.get()[0] is None        # and they are not served to anyone
