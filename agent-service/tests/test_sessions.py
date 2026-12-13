from app.ratelimit import RateLimiter
from app.sessions import SessionStore


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_sessions_expire_after_ttl():
    clock = Clock()
    store = SessionStore(ttl_seconds=60, max_sessions=10, clock=clock)
    sid, _ = store.create(object())
    clock.now = 59
    assert store.get(sid) is not None
    clock.now = 59 + 61
    assert store.get(sid) is None


def test_least_recently_used_session_is_evicted_at_capacity():
    store = SessionStore(ttl_seconds=600, max_sessions=2, clock=Clock())
    a, _ = store.create(object())
    b, _ = store.create(object())
    store.get(a)
    c, _ = store.create(object())
    assert store.get(b) is None and store.get(a) is not None and store.get(c) is not None


def test_rate_limiter_allows_n_per_minute_then_blocks():
    clock = Clock()
    limiter = RateLimiter(per_minute=2, clock=clock)
    assert limiter.check("ip") is None and limiter.check("ip") is None
    wait = limiter.check("ip")
    assert wait is not None and 0 < wait <= 60
    assert limiter.check("other-ip") is None
    clock.now = 61
    assert limiter.check("ip") is None


def test_rate_limiter_off_when_zero():
    limiter = RateLimiter(per_minute=0)
    assert all(limiter.check("ip") is None for _ in range(100))
