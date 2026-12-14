"""Lightweight thread-safe in-memory per-IP sliding-window rate limiter for public deployments."""
from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import Request

from app.errors import AppError

_LOCK = threading.Lock()
_BUCKETS: dict[tuple[str, str], deque[float]] = {}
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _client_ip(request: Request | None) -> str:
    if request is None:
        return "127.0.0.1"
    fwd = (request.headers.get("x-forwarded-for") or "").strip()
    if fwd:
        first = fwd.split(",")[0].strip()
        if first:
            return first
    return (request.client.host if request.client else "127.0.0.1").strip()


def check_rate_limit(
    request: Request | None,
    bucket: str,
    *,
    max_requests: int = 12,
    window_seconds: int = 60,
) -> None:
    """Enforce sliding-window per-IP rate limit on public non-loopback requests."""
    ip = _client_ip(request)
    if ip.lower() in _LOCAL_HOSTS:
        return
    now = time.monotonic()
    cutoff = now - float(window_seconds)
    key = (bucket, ip)
    with _LOCK:
        dq = _BUCKETS.get(key)
        if dq is None:
            dq = deque()
            _BUCKETS[key] = dq
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_requests:
            raise AppError(
                "RATE_LIMITED",
                f"请求过于频繁（{window_seconds} 秒内最多 {max_requests} 次），请稍后再试。",
                429,
            )
        dq.append(now)
        # Bound memory if many distinct IPs hit the server
        if len(_BUCKETS) > 4096:
            stale_keys = [k for k, v in _BUCKETS.items() if not v or v[-1] <= cutoff]
            for k in stale_keys[:1024]:
                _BUCKETS.pop(k, None)
