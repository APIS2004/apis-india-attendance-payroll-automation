"""In-memory sign-in rate limiter (one web process, 2-3 users: no shared store needed).

Counts FAILED sign-ins per client address in a sliding window. Combined with the per-account lockout in
security/authentication.py it stops password guessing against one account and spraying across accounts.
Behind IIS every request comes from 127.0.0.1, so the limit then applies to everyone together - acceptable for a
handful of users and safer than trusting a forwarded-for header.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

MAX_FAILURES = 10
WINDOW_SECONDS = 600


class LoginRateLimiter:
    def __init__(self, max_failures: int = MAX_FAILURES, window_seconds: int = WINDOW_SECONDS, clock=time.monotonic) -> None:
        self.max_failures, self.window, self._clock = max_failures, window_seconds, clock
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        q = self._failures[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, key: str) -> int:
        """Seconds to wait, or 0 when another attempt is allowed."""
        with self._lock:
            now = self._clock()
            q = self._trim(key, now)
            return int(self.window - (now - q[0])) + 1 if len(q) >= self.max_failures else 0

    def failed(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            self._trim(key, now).append(now)

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
