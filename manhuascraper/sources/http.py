"""Shared HTTP client for sources.

Uses curl_cffi so requests carry a real browser TLS fingerprint, which gets
past most Cloudflare "bot fight" checks without running a browser. Every
source gets its own client with its own rate limit and cookie jar.

A client can keep a small pool of sessions (``pool_size``) so several
requests run at the same time, each over its own kept-alive connection.
The rate limit is shared by the whole pool, and a 429 or 503 answer slows
down every request of that client, not just the one that got it.

A 403 from a bot wall (Cloudflare, DDoS-Guard) is a block, not a missing page
(4.11.0): the whole client pauses, longer each time the site blocks again, and
runs at a fraction of its rate until requests go through again for a while.
A 403 without those signs (a file store's "access denied") stays an error.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any, Iterator

from curl_cffi import requests as cffi

try:
    from curl_cffi import CurlOpt

    _MAXCONNECTS_OPT: dict[Any, Any] = {CurlOpt.MAXCONNECTS: 2}
except Exception:  # older curl_cffi or stubbed module
    _MAXCONNECTS_OPT = {}

#: Seconds an extra pooled session may sit idle before being closed to free BoringSSL/libcurl buffers.
IDLE_SESSION_TIMEOUT = 60.0

log = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "Accept-Language": "en-US,en;q=0.9",
}


class HttpError(Exception):
    def __init__(self, status: int, url: str, body: str = "", blocked: bool = False) -> None:
        if blocked:
            super().__init__(f"Blocked by {_host(url)} (HTTP {status}, bot protection) for {url}")
        else:
            super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.body = body
        #: The site's bot protection turned the request away (see :func:`looks_blocked`).
        self.blocked = blocked


def _host(url: str) -> str:
    parts = url.split("/")
    return parts[2] if len(parts) > 2 else url


#: Text only bot walls put in a 403 page: Cloudflare's challenge ("Just a moment..."), its block
#: pages ("Attention Required!", "Sorry, you have been blocked", "Access denied | ... used
#: Cloudflare", "error code: 1020"), and DDoS-Guard. Not a plain "Access Denied", which file stores
#: such as S3 answer for a missing file.
BLOCK_MARKERS = (
    "just a moment...", "cf-chl", "challenge-platform", "cf-error-details", "attention required!",
    "sorry, you have been blocked", "used cloudflare to restrict access", "error code: 10",
    "ddos-guard", "cf-turnstile",
)

#: First pause after a block, and the longest one (seconds). Each block in a row doubles it.
BLOCK_PAUSE = 30.0
BLOCK_PAUSE_MAX = 600.0


def looks_blocked(resp: Any) -> bool:
    """Whether a response is a bot wall turning us away, not the site's own answer."""
    if resp.status_code != 403:
        return False
    try:
        headers = {str(k).lower(): v for k, v in resp.headers.items()}
    except Exception:
        headers = {}
    if headers.get("cf-mitigated"):
        return True
    try:
        text = (resp.text or "")[:20000].lower()
    except Exception:
        return False
    return any(m in text for m in BLOCK_MARKERS)


_local = threading.local()


@contextlib.contextmanager
def discovery() -> Iterator[None]:
    """Background lookups can try next scan instead of sleeping through a site's cooldown."""
    before = getattr(_local, "discovery", False)
    _local.discovery = True
    try:
        yield
    finally:
        _local.discovery = before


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
        self._cooldown = (0.0, 0)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._urgent = 0
        #: The interval is multiplied by this while a site blocks us (1, 2, 4 or 8).
        self.slow_factor = 1
        self._ok = 0

    #: The slowest a blocked site gets, and how many requests in a row must go through
    #: before the rate doubles again.
    MAX_SLOW_FACTOR = 8
    RECOVER_AFTER = 50

    def set_rate(self, rate: float) -> None:
        with self._lock:
            self.interval = 1.0 / rate if rate > 0 else 0.0

    def slow_down(self) -> None:
        """Halve the rate (down to 1/8), until enough requests go through again."""
        with self._lock:
            self.slow_factor = min(self.slow_factor * 2, self.MAX_SLOW_FACTOR)
            self._ok = 0

    def went_through(self) -> None:
        """A request was answered: after enough in a row, double the rate again."""
        if self.slow_factor == 1:
            return
        with self._lock:
            self._ok += 1
            if self._ok >= self.RECOVER_AFTER:
                self.slow_factor = max(1, self.slow_factor // 2)
                self._ok = 0

    def _interval(self) -> float:
        if self.slow_factor == 1:
            return self.interval
        # A site without a limit still gets one while it blocks us: one request a second, slowed.
        return (self.interval or 1.0) * self.slow_factor

    def cool_down(self, seconds: float, status: int = 429) -> None:
        """Hold back every caller for ``seconds`` (the site asked us to slow down)."""
        with self._lock:
            until = time.monotonic() + seconds
            if until > self._cooldown[0]:
                self._cooldown = (until, status)
            self._next = max(self._next, until)

    def wait(self, discovery_url: str | None = None) -> None:
        urgent = _is_urgent() and discovery_url is None
        with self._cond:
            if urgent:
                self._urgent += 1
            else:
                while True:
                    until, status = self._cooldown
                    if discovery_url is not None and time.monotonic() < until:
                        raise HttpError(status, discovery_url, blocked=status == 403)
                    if not self._urgent:
                        break
                    self._cond.wait(1.0)
            now = time.monotonic()
            delay = self._next - now
            interval = self._interval()
            if interval or delay > 0:
                self._next = max(now, self._next) + interval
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
        idle_timeout: float = IDLE_SESSION_TIMEOUT,
    ) -> None:
        self.impersonate = impersonate
        self.timeout = timeout
        self.idle_timeout = idle_timeout
        self._session = self._new_session()
        self.limiter = RateLimiter(rate_limit)
        self.retries = retries
        #: How many times a site told us to slow down (429/503); shown in the UI.
        self.throttled = 0
        #: How many times the site's bot protection turned us away (403); shown in the UI.
        self.blocked = 0
        self._block_streak = 0
        self._block_lock = threading.Lock()
        # curl_cffi sessions are not thread-safe, so each request borrows one
        # session from the pool. The first one is ``self.session`` (it holds
        # the cookies sources set); more are made when they are needed.
        # Requests marked first_in_line() get the next free session before the others.
        self._sessions = [self._session]
        self._idle = [self._session]
        self._last_used: dict[int, float] = {}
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
        # Cap libcurl's per-handle connection cache (MAXCONNECTS=2) so pooled sessions do not
        # keep 5 idle TLS/HTTP2 connections each.
        kwargs: dict[str, Any] = {"impersonate": self.impersonate, "timeout": self.timeout}
        if _MAXCONNECTS_OPT:
            kwargs["curl_options"] = dict(_MAXCONNECTS_OPT)
        try:
            session = cffi.Session(**kwargs, use_thread_local_curl=False)
        except TypeError:  # curl_cffi before 0.10 or without curl_options
            kwargs.pop("curl_options", None)
            try:
                session = cffi.Session(**kwargs, use_thread_local_curl=False)
            except TypeError:
                session = cffi.Session(**kwargs)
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
                        session = self._idle.pop()
                        self._last_used.pop(id(session), None)
                        return session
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
                self._last_used.pop(id(session), None)
                if extra and session in self._sessions:
                    self._sessions.remove(session)
                session.close()
            else:
                self._last_used[id(session)] = time.monotonic()
                self._idle.append(session)
            self._cond.notify_all()

    def prune_idle(self, max_idle: float | None = None) -> int:
        """Close extra pooled sessions idle longer than ``max_idle`` seconds.

        The primary ``self.session`` (which holds any cookies sources set) is kept; extra
        burst sessions are closed so their BoringSSL/libcurl buffers return to the OS.
        """
        timeout = self.idle_timeout if max_idle is None else max_idle
        cutoff = time.monotonic() - timeout
        to_close: list[cffi.Session] = []
        with self._cond:
            if self._closed or len(self._sessions) <= 1:
                return 0
            kept: list[cffi.Session] = []
            for session in self._idle:
                used = self._last_used.get(id(session), 0.0)
                if session is not self._session and used and used <= cutoff:
                    to_close.append(session)
                    self._last_used.pop(id(session), None)
                    if session in self._sessions:
                        self._sessions.remove(session)
                else:
                    kept.append(session)
            self._idle = kept
        for session in to_close:
            try:
                session.close()
            except Exception:
                pass
        return len(to_close)

    def request(self, method: str, url: str, *, check: bool = True,
                wait_for_cooldown: bool = False, **kwargs: Any) -> cffi.Response:
        last_exc: Exception | None = None
        scanning = getattr(_local, "discovery", False)
        for attempt in range(self.retries):
            # A dedicated feed worker may reserve the first slot after a cooldown.
            # Ordinary library checks still skip this site immediately.
            self.limiter.wait(url if scanning and not wait_for_cooldown else None)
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
                        self.limiter.cool_down(min(wait, 120), resp.status_code)
                        if scanning:
                            if check:
                                raise HttpError(resp.status_code, url, resp.text[:500])
                            return resp
                    else:
                        time.sleep(wait)
                    continue
                if resp.status_code == 403 and looks_blocked(resp):
                    self._was_blocked(url)
                    if not scanning and attempt < self.retries - 1:
                        continue  # waits for the pause in limiter.wait()
                    if check:
                        raise HttpError(403, url, resp.text[:500], blocked=True)
                    return resp
                if resp.status_code < 400:
                    self._went_through()
                if check and resp.status_code >= 400:
                    raise HttpError(resp.status_code, url, resp.text[:500])
                return resp
            time.sleep(2 ** attempt)
        raise HttpError(0, url, str(last_exc))

    def _was_blocked(self, url: str) -> None:
        """The site's bot protection said no: pause every request to it, longer each time, and slow down."""
        with self._block_lock:
            self.blocked += 1
            self._block_streak += 1
            # Cap the exponent: after ~1000 blocks in a row 2 ** n no longer fits in a float.
            pause = min(BLOCK_PAUSE * 2 ** min(self._block_streak - 1, 16), BLOCK_PAUSE_MAX)
        self.limiter.cool_down(pause, 403)
        self.limiter.slow_down()
        log.warning("%s blocked us (HTTP 403, bot protection); pausing %gs and running at 1/%d speed",
                    _host(url), pause, self.limiter.slow_factor)

    def _went_through(self) -> None:
        if self._block_streak:
            with self._block_lock:
                self._block_streak = 0
        self.limiter.went_through()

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
            self._last_used.clear()
        for session in idle:
            session.close()
