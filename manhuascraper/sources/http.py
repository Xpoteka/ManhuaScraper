"""Shared HTTP client for sources.

Uses curl_cffi so requests carry a real browser TLS fingerprint, which gets
past most Cloudflare "bot fight" checks without running a browser. Every
source gets its own client with its own rate limit and cookie jar.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from curl_cffi import requests as cffi

DEFAULT_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
}


class HttpError(Exception):
    def __init__(self, status: int, url: str, body: str = "") -> None:
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.body = body


class RateLimiter:
    """Simple thread-safe limiter: at most ``rate`` calls per second."""

    def __init__(self, rate: float) -> None:
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


class HttpClient:
    def __init__(
        self,
        rate_limit: float = 2.0,
        impersonate: str = "chrome",
        timeout: float = 30.0,
        retries: int = 3,
    ) -> None:
        self.session = cffi.Session(impersonate=impersonate, timeout=timeout)
        self.session.headers.update(DEFAULT_HEADERS)
        self.limiter = RateLimiter(rate_limit)
        self.retries = retries
        # curl_cffi sessions are not thread-safe; the web UI and the download
        # worker share one client per source, so requests take turns.
        self._lock = threading.Lock()

    def request(self, method: str, url: str, *, check: bool = True, **kwargs: Any) -> cffi.Response:
        last_exc: Exception | None = None
        for attempt in range(self.retries):
            self.limiter.wait()
            try:
                with self._lock:
                    resp = self.session.request(method, url, **kwargs)
            except Exception as exc:  # network errors
                last_exc = exc
            else:
                # Retry on rate limiting and server errors, not on client errors.
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries - 1:
                    retry_after = resp.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt)
                    continue
                if check and resp.status_code >= 400:
                    raise HttpError(resp.status_code, url, resp.text[:500])
                return resp
            time.sleep(2 ** attempt)
        raise HttpError(0, url, str(last_exc))

    def get(self, url: str, **kwargs: Any) -> cffi.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> cffi.Response:
        return self.request("POST", url, **kwargs)

    def cookie(self, name: str) -> str | None:
        # Iterate instead of .get(): a cookie set for both "x.com" and ".x.com"
        # would make .get() raise. The last one set wins.
        value = None
        for c in self.session.cookies.jar:
            if c.name == name:
                value = c.value
        return value

    def set_cookie(self, name: str, value: str, domain: str) -> None:
        self.session.cookies.set(name, value, domain=domain)

    def close(self) -> None:
        self.session.close()
