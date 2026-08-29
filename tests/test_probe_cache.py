from core.probe_cache import ProbeCache


def test_put_then_get():
    cache = ProbeCache()
    cache.put("u", "value")
    assert cache.get("u") == "value"


def test_miss_returns_none():
    assert ProbeCache().get("nothing") is None


def test_entries_expire(monkeypatch):
    import core.probe_cache as mod
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    cache = ProbeCache(ttl_seconds=10)
    cache.put("u", "value")
    now[0] += 9
    assert cache.get("u") == "value"
    now[0] += 2
    assert cache.get("u") is None


def test_oldest_entry_is_evicted_at_capacity():
    cache = ProbeCache(max_entries=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("c", 3)
    assert cache.get("a") is None
    assert cache.get("b") == 2 and cache.get("c") == 3
