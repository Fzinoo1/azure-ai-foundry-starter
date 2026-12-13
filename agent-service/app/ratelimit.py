"""Sliding-window rate limit per client IP. The endpoint is public and each request costs tokens."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute, self._clock = per_minute, clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> float | None:
        """Record a hit. Return None if allowed, otherwise seconds until the next slot frees."""
        if self.per_minute <= 0:
            return None
        now = self._clock()
        hits = self._hits[key]
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return max(0.0, 60 - (now - hits[0]))
        hits.append(now)
        return None


def client_ip(request: Request) -> str:
    """Container Apps ingress appends the caller's address to X-Forwarded-For, so take the last entry."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"
