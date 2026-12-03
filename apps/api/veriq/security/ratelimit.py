"""In-process sliding-window rate limiter. Single API instance only; move to Redis when scaling out."""

from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float):
        self.limit, self.window = limit, window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def _trim(self, key: str) -> deque[float]:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        """True if the key used up its budget (does not count as a hit)."""
        return len(self._trim(key)) >= self.limit

    def hit(self, key: str) -> None:
        """Record one event (e.g. a failed login) without checking the limit."""
        self._trim(key).append(time.monotonic())

    def reset(self) -> None:
        self._hits.clear()
