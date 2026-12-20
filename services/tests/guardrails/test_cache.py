from guardrails import TTLCache


def test_cache_expiry():
    clock = {"t": 1000.0}
    cache = TTLCache(now=lambda: clock["t"])
    cache.set("k", "v", ttl_seconds=10)
    clock["t"] += 5
    assert cache.get("k") == "v"
    clock["t"] += 6
    assert cache.get("k") is None


def test_cache_zero_ttl_never_stores():
    cache = TTLCache(now=lambda: 0.0)
    cache.set("k", "v", ttl_seconds=0)
    assert cache.get("k") is None
