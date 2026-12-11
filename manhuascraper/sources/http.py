"""Shared HTTP client for sources.

Uses curl_cffi so requests carry a real browser TLS fingerprint, which gets
past most Cloudflare "bot fight" checks without running a browser. Every
source gets its own client with its own rate limit and cookie jar.

A client can keep a small pool of sessions (``pool_size``) so several
requests run at the same time, each over its own kept-alive connection.
The rate limit is shared by the whole pool, and a 429 or 503 answer slows
down every request of that client, not just the one that got it.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any, Iterator

from curl_cffi import requests as cffi

log = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
}


class HttpError(Exception):
    def __init__(self, status: int, url: str, body: str = "") -> None:
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.body = body


_local = threading.local()


@contextlib.contextmanager
def first_in_line() -> Iterator[None]:
    """Requests made by this thread inside the block go ahead of other waiting ones (4.9.0).

    A download asks a site for a chapter's page list through the same client as the library
    check and the latest-releases feeds; with this it no longer queues behind them.
    """
    before = getattr(_local, "urgent", False)
    _local.urgent = True
    try:
        yield
    finally:
        _local.urgent = before


def _is_urgent() -> bool:
    return getattr(_local, "urgent", False)


class RateLimiter:
    """Simple thread-safe limiter: at most ``rate`` calls per second.

    Callers marked :func:`first_in_line` take the next free slot; the others wait until no
    such caller is waiting.
    """

    def __init__(self, rate: float) -> None:
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._next = 0.0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._urgent = 0

    def set_rate(self, rate: float) -> None:
        with self._lock:
            self.interval = 1.0 / rate if rate > 0 else 0.0

    def cool_down(self, seconds: float) -> None:
        """Hold back every caller for ``seconds`` (the site asked us to slow down)."""
        with self._lock:
            self._next = max(self._next, time.monotonic() + seconds)

    def wait(self) -> None:
        urgent = _is_urgent()
        with self._cond:
            if urgent:
                self._urgent += 1
            else:
                while self._urgent:
                    self._cond.wait(1.0)
            now = time.monotonic()
            delay = self._next - now
            if self.interval or delay > 0:
                self._next = max(now, self._next) + self.interval
        try:
            if delay > 0:
                time.sleep(delay)
        finally:
            if urgent:
                with self._cond:
                    self._urgent -= 1
                    self._cond.notify_all()


class HttpClient:
    def __init__(
        self,
        rate_limit: float = 2.0,
        impersonate: str = "chrome",
        timeout: float = 30.0,
        retries: int = 3,
        pool_size: int = 1,
    ) -> None:
        self.impersonate = impersonate
        self.timeout = timeout
        self._session = self._new_session()
        self.limiter = RateLimiter(rate_limit)
        self.retries = retries
        #: How many times a site told us to slow down (429/503); shown in the UI.
        self.throttled = 0
        # curl_cffi sessions are not thread-safe, so each request borrows one
        # session from the pool. The first one is ``self.session`` (it holds
        # the cookies sources set); more are made when they are needed.
        # Requests marked first_in_line() get the next free session before the others.
        self._sessions = [self._session]
        self._idle = [self._session]
        self._pool_size = max(1, pool_size)
        self._cond = threading.Condition()
        self._urgent = 0
        self._closed = False

    @property
    def session(self) -> cffi.Session:
        """The first session: it holds the cookies sources set, and new ones copy it."""
        return self._session

    @session.setter
    def session(self, value: cffi.Session) -> None:  # tests swap in a scripted session
        with self._cond:
            old = self._session
            self._session = value
            self._sessions = [value if s is old else s for s in self._sessions]
            self._idle = [value if s is old else s for s in self._idle]

    def _new_session(self) -> cffi.Session:
        # One curl handle per session, not one per thread that ever used it (4.9.0). The pool
        # already hands a session to one thread at a time; with a handle per thread, every
        # download worker kept its own handle (and open connection) for every session of every
        # site, until the app ran out of open files ("[Errno 24] Too many open files").
        try:
            session = cffi.Session(impersonate=self.impersonate, timeout=self.timeout,
                                   use_thread_local_curl=False)
        except TypeError:  # curl_cffi before 0.10
            session = cffi.Session(impersonate=self.impersonate, timeout=self.timeout)
        session.headers.update(DEFAULT_HEADERS)
        return session

    def set_pool_size(self, size: int) -> None:
        """Allow up to ``size`` requests at the same time."""
        with self._cond:
            self._pool_size = max(1, size)
            self._cond.notify_all()

    def set_rate(self, rate: float) -> None:
        self.limiter.set_rate(rate)

    @contextlib.contextmanager
    def _borrowed(self) -> Iterator[cffi.Session]:
        session = self._borrow()
        try:
            yield session
        finally:
            self._give_back(session)

    def _borrow(self) -> cffi.Session:
        urgent = _is_urgent()
        with self._cond:
            if urgent:
                self._urgent += 1
            try:
                while True:
                    if self._idle and (urgent or not self._urgent):
                        return self._idle.pop()
                    if len(self._sessions) < self._pool_size:
                        session = self._new_session()
                        session.headers.update(self.session.headers)
                        session.cookies.update(self.session.cookies)
                        self._sessions.append(session)
                        return session
                    self._cond.wait()
            finally:
                if urgent:
                    self._urgent -= 1

    def _give_back(self, session: cffi.Session) -> None:
        with self._cond:
            extra = session is not self.session and len(self._sessions) > self._pool_size
            if self._closed or extra:  # closed meanwhile, or the pool got smaller
                if extra:
                    self._sessions.remove(session)
                session.close()
            else:
                self._idle.append(session)
            self._cond.notify_all()

    def request(self, method: str, url: str, *, check: bool = True, **kwargs: Any) -> cffi.Response:
        last_exc: Exception | None = None
        for attempt in range(self.retries):
            self.limiter.wait()
            try:
                with self._borrowed() as session:
                    resp = session.request(method, url, **kwargs)
            except Exception as exc:  # network errors
                last_exc = exc
            else:
                # Retry on rate limiting and server errors, not on client errors.
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries - 1:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt
                    if resp.status_code in (429, 503):
                        # Every request of this site waits, not just this one.
                        self.throttled += 1
                        log.warning("%s asked us to slow down (HTTP %s); pausing %gs", url.split("/")[2],
                                    resp.status_code, wait)
                        self.limiter.cool_down(min(wait, 120))
                    else:
                        time.sleep(wait)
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
        for session in list(self._sessions):
            session.cookies.set(name, value, domain=domain)

    def close(self) -> None:
        """Close the idle sessions now and the busy ones when their request ends."""
        with self._cond:
            self._closed = True
            idle, self._idle = self._idle, []
        for session in idle:
            session.close()
