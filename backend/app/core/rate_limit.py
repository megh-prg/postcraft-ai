"""Small in-memory sliding-window rate limiter (per client IP).

Good enough for a single-process deployment; swap for Redis-backed limiting
when running multiple workers.
"""
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, Request, status


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, key: str) -> None:
        if self.limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = int(self.window - (now - q[0])) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many requests. Please wait {retry} seconds and try again.",
                    headers={"Retry-After": str(retry)},
                )
            q.append(now)


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def text_rate_limit(request: Request) -> None:
    request.app.state.text_limiter.check(client_key(request))


def image_rate_limit(request: Request) -> None:
    request.app.state.image_limiter.check(client_key(request))
