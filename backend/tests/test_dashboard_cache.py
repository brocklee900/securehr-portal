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


def test_keys_are_cached_separately_and_invalidate_clears_them_all():
    cache = DashboardCache()
    _, generation = cache.get()
    cache.put({"who": "hr"}, generation)
    cache.put({"who": "bob"}, generation, ("team", 110039, "d001"))
    assert cache.get()[0] == {"who": "hr"}
    assert cache.get(("team", 110039, "d001"))[0] == {"who": "bob"}
    assert cache.get(("team", 110114, "d002"))[0] is None
    cache.invalidate()
    assert cache.get()[0] is None and cache.get(("team", 110039, "d001"))[0] is None


def test_the_cache_holds_a_limited_number_of_entries():
    cache = DashboardCache(max_entries=2)
    _, generation = cache.get()
    for n in range(3):
        cache.put({"n": n}, generation, n)
    assert cache.get(0)[0] is None                     # oldest dropped
    assert (cache.get(1)[0], cache.get(2)[0]) == ({"n": 1}, {"n": 2})
