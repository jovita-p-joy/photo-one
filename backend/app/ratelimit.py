"""In-process sliding-window rate limiter (no Redis).

Each key (e.g. "upload:ip:1.2.3.4") keeps the times of its recent hits. A hit is refused
when `limit` hits already happened in the last `window_s` seconds.
Limits are per API process: with several uvicorn workers each counts on its own, so the real
limit is limit x workers. Fine for one server; a shared store would be needed beyond that.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()  # FastAPI runs sync endpoints in a thread pool

    def hit(self, key: str, limit: int, window_s: float) -> float | None:
        """Record a hit. Returns None if allowed, else seconds until the next hit is allowed."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window_s:  # forget hits older than the window
                q.popleft()
            if len(q) >= limit:
                return q[0] + window_s - now
            q.append(now)
            return None

    def check(self, key: str, limit: int, window_s: float) -> None:
        """hit(), raising 429 Too Many Requests (with Retry-After) when over the limit."""
        wait = self.hit(key, limit, window_s)
        if wait is not None:
            raise HTTPException(429, "Too many requests. Please wait a few minutes and try again.",
                                headers={"Retry-After": str(int(wait) + 1)})

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    # The direct peer. Behind a reverse proxy, uvicorn's --proxy-headers sets this from
    # X-Forwarded-For (only trust that when the proxy is ours).
    return request.client.host if request.client else "unknown"
