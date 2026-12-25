"""The shared HTTP client: retries, errors, rate limiting and cookies."""

from __future__ import annotations

import pytest

from manhuascraper.sources import http as http_mod
from manhuascraper.sources.http import HttpClient, HttpError, RateLimiter


class Resp:
    def __init__(self, status=200, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}


class ScriptedSession:
    """Plays back a list of responses (or exceptions) in order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        pass


@pytest.fixture
def sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    return slept


def client(script, retries=3):
    c = HttpClient(rate_limit=0, retries=retries)
    c.session.close()
    c.session = ScriptedSession(script)
    return c


def test_returns_first_good_response(sleeps):
    c = client([Resp(200, "ok")])
    assert c.get("https://x.example/a", params={"q": 1}).text == "ok"
    assert c.session.calls == [("GET", "https://x.example/a", {"params": {"q": 1}})]
    assert sleeps == []


def test_retries_server_errors_with_backoff(sleeps):
    c = client([Resp(503), Resp(502), Resp(200, "ok")])
    assert c.get("https://x.example").text == "ok"
    assert sleeps[:2] == [pytest.approx(1, abs=0.01), 2]  # (the fake clock never moves on)
    assert c.throttled == 1


def test_honours_retry_after(sleeps):
    c = client([Resp(429, headers={"Retry-After": "7"}), Resp(200)])
    c.get("https://x.example")
    assert sleeps == [pytest.approx(7.0, abs=0.01)]


def test_slow_down_holds_back_every_request(monkeypatch):
    now = [100.0]
    slept = []
    monkeypatch.setattr(http_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    limiter = RateLimiter(0)
    limiter.cool_down(30)
    limiter.wait()
    limiter.wait()  # another thread: also waits, the clock did not move
    assert slept == [30, 30]
    now[0] = 131.0
    limiter.wait()
    assert slept == [30, 30]


def test_pool_runs_requests_at_the_same_time(monkeypatch):
    import threading

    c = HttpClient(rate_limit=0, pool_size=3)
    made = []
    inside = threading.Barrier(3, timeout=5)

    class S(ScriptedSession):
        headers: dict = {}
        cookies: dict = {}

        def request(self, method, url, **kw):
            inside.wait()  # only passes when 3 requests are in flight together
            return Resp(200, url)

    monkeypatch.setattr(c, "_new_session", lambda: made.append(1) or S([]))
    c.session.close()
    c.session = S([])
    c._idle = [c.session]
    c._sessions = [c.session]
    results = []
    threads = [threading.Thread(target=lambda i=i: results.append(c.get(f"https://x.example/{i}").text)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [f"https://x.example/{i}" for i in range(3)]
    assert len(made) == 2  # the first session plus two more, never more than the pool size


def test_gives_up_after_last_retry(sleeps):
    c = client([Resp(503, "busy")] * 3)
    with pytest.raises(HttpError) as err:
        c.get("https://x.example")
    assert err.value.status == 503 and err.value.body == "busy"


def test_client_errors_are_not_retried(sleeps):
    c = client([Resp(404, "nope")])
    with pytest.raises(HttpError) as err:
        c.post("https://x.example/p")
    assert err.value.status == 404 and "HTTP 404 for https://x.example/p" in str(err.value)
    assert len(c.session.calls) == 1


def test_check_false_returns_error_responses(sleeps):
    c = client([Resp(403, "cloudflare")])
    assert c.get("https://x.example", check=False).status_code == 403


def test_network_errors_are_retried_then_raised(sleeps):
    c = client([ConnectionError("reset"), ConnectionError("reset"), ConnectionError("dns")])
    with pytest.raises(HttpError) as err:
        c.get("https://x.example")
    assert err.value.status == 0 and "dns" in err.value.body
    assert sleeps == [1, 2, 4]


def test_network_error_then_success(sleeps):
    c = client([TimeoutError("slow"), Resp(200, "ok")])
    assert c.get("https://x.example").text == "ok"


def test_rate_limiter_spaces_out_calls(monkeypatch):
    now = [100.0]
    slept = []
    monkeypatch.setattr(http_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    limiter = RateLimiter(2.0)  # one call every 0.5 s
    for _ in range(3):
        limiter.wait()
    assert slept == [0.5, 1.0]


def test_rate_limit_zero_means_unlimited(monkeypatch):
    slept = []
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    limiter = RateLimiter(0)
    for _ in range(5):
        limiter.wait()
    assert slept == []


def test_cookie_lookup_tolerates_duplicate_domains():
    c = HttpClient(rate_limit=0)
    c.set_cookie("mhub_access", "old", "mangahub.io")
    c.set_cookie("mhub_access", "new", ".mangahub.io")
    assert c.cookie("mhub_access") in ("old", "new")
    assert c.cookie("missing") is None
    c.close()


def test_downloads_go_ahead_of_other_requests_on_a_busy_site():
    """4.9.0: a chapter's page list does not wait behind the library check on the same site."""
    import threading
    import time as real_time

    from manhuascraper.sources.http import first_in_line

    c = HttpClient(rate_limit=0)
    order = []
    started = threading.Event()
    release = threading.Event()

    class S(ScriptedSession):
        def request(self, method, url, **kw):
            if url.endswith("/hold"):
                started.set()
                release.wait(5)
            order.append(url.rsplit("/", 1)[1])
            return Resp(200, url)

    c.session = S([])
    c._idle = [c.session]
    c._sessions = [c.session]

    def check(name):
        c.get(f"https://x.example/{name}")

    def download():
        with first_in_line():
            c.get("https://x.example/pages")

    holder = threading.Thread(target=check, args=("hold",))
    holder.start()
    started.wait(5)
    waiting = [threading.Thread(target=check, args=(f"check{i}",)) for i in range(3)]
    for t in waiting:
        t.start()
    real_time.sleep(0.1)
    urgent = threading.Thread(target=download)
    urgent.start()
    real_time.sleep(0.1)
    release.set()
    for t in [holder, *waiting, urgent]:
        t.join(5)
    assert order[0] == "hold" and order[1] == "pages"
    assert sorted(order[2:]) == ["check0", "check1", "check2"]



def test_sessions_keep_one_curl_handle_whatever_thread_uses_them():
    """4.9.0: a handle per thread per session ran the app out of open files."""
    c = HttpClient(rate_limit=0, pool_size=2)
    assert c.session._use_thread_local_curl is False
    c.close()


def test_open_files_limit_is_raised(monkeypatch):
    resource = pytest.importorskip("resource")
    from manhuascraper import service

    calls = []
    monkeypatch.setattr(resource, "getrlimit", lambda what: (1024, 1048576))
    monkeypatch.setattr(resource, "setrlimit", lambda what, lim: calls.append(lim))
    service._raise_open_files_limit()
    assert calls == [(65536, 1048576)]


def test_closing_waits_for_a_busy_session():
    """A session in use is closed when its request ends, not under it (curl would crash)."""
    c = HttpClient(rate_limit=0)
    closed = []

    class S(ScriptedSession):
        def close(self):
            closed.append(self)

    c.session = S([Resp(200, "ok")])
    c._idle = [c.session]
    c._sessions = [c.session]
    with c._borrowed() as s:
        c.close()
        assert closed == []
    assert closed == [s]


# -- blocks (403 from bot protection), 4.11.0 ------------------------------

CF_CHALLENGE = "<html><head><title>Just a moment...</title></head><body>challenge-platform</body></html>"


def test_plain_403_is_not_a_block(sleeps):
    # A file store's "access denied" for a missing file (Hentara) stays an ordinary error.
    c = client([Resp(403, "<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>")])
    with pytest.raises(HttpError) as e:
        c.get("https://x.example/a.json")
    assert e.value.status == 403 and not e.value.blocked
    assert c.blocked == 0 and c.limiter.slow_factor == 1
    assert len(c.session.calls) == 1


@pytest.mark.parametrize("resp", [
    Resp(403, CF_CHALLENGE),
    Resp(403, "<title>Attention Required! | Cloudflare</title> Sorry, you have been blocked"),
    Resp(403, "error code: 1020"),
    Resp(403, "", headers={"cf-mitigated": "challenge"}),
    Resp(403, "<title>DDoS-Guard</title>"),
])
def test_bot_wall_is_a_block(resp):
    assert http_mod.looks_blocked(resp)


def test_block_pauses_retries_and_slows_down(monkeypatch):
    now = [100.0]
    slept = []
    monkeypatch.setattr(http_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    c = client([Resp(403, CF_CHALLENGE), Resp(200, "ok")])
    assert c.get("https://x.example/series").text == "ok"
    assert slept == [30]  # the retry waited for the pause
    assert c.blocked == 1 and c.limiter.slow_factor == 2


def test_blocks_in_a_row_pause_longer_and_then_give_up(sleeps):
    c = client([Resp(403, CF_CHALLENGE)] * 3)
    with pytest.raises(HttpError) as e:
        c.get("https://x.example/series")
    assert e.value.blocked and e.value.status == 403
    assert "Blocked by x.example" in str(e.value)
    assert c.blocked == 3 and c.limiter.slow_factor == 8
    # 30 s, then 60 s (doubling); the clock barely moves, so each wait is about the full pause.
    assert sleeps[:2] == [pytest.approx(30, abs=0.1), pytest.approx(60, abs=0.1)]


def test_a_long_block_streak_keeps_the_longest_pause(sleeps):
    # 4.11.0 computed 30 * 2 ** streak before the cap: past ~1025 blocks in a row that is too
    # large for a float, and every request failed with "int too large to convert to float".
    c = client([Resp(403, CF_CHALLENGE)])
    c._block_streak = 5000
    c._was_blocked("https://x.example/a.webp")
    assert c._block_streak == 5001
    assert c.limiter._next - http_mod.time.monotonic() == pytest.approx(http_mod.BLOCK_PAUSE_MAX, abs=1)


def test_slowed_site_recovers_after_requests_go_through(sleeps):
    c = client([Resp(403, CF_CHALLENGE)] + [Resp(200)] * RateLimiter.RECOVER_AFTER)
    for _ in range(RateLimiter.RECOVER_AFTER):
        c.get("https://x.example")
    assert c.limiter.slow_factor == 1
    assert c._block_streak == 0


def test_slowed_limiter_spaces_requests(monkeypatch):
    now = [100.0]
    slept = []
    monkeypatch.setattr(http_mod.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(http_mod.time, "sleep", slept.append)
    limiter = RateLimiter(4)  # 0.25 s apart
    limiter.slow_down()  # 0.5 s apart
    limiter.wait()
    limiter.wait()
    assert slept == [pytest.approx(0.5)]
    unlimited = RateLimiter(0)
    unlimited.slow_down()  # no limit still gets one: 1 s, slowed to 2 s
    assert unlimited._interval() == 2.0


def test_hentara_block_is_not_series_not_found():
    from manhuascraper.sources.base import SourceError
    from manhuascraper.sources.hentara import Hentara

    src = Hentara()

    def blocked(*a, **kw):
        raise HttpError(403, "https://hentara.example/x.json", blocked=True)

    src._json = blocked
    with pytest.raises(HttpError):
        src.get_series("some-series")

    def missing(*a, **kw):
        raise HttpError(403, "https://hentara.example/x.json")

    src._json = missing
    with pytest.raises(SourceError):
        src.get_series("some-series")


def test_discovery_defers_a_block_without_sleeping_or_retrying(sleeps, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(http_mod.time, "monotonic", lambda: now[0])
    c = client([Resp(403, CF_CHALLENGE), Resp(200, "ok")])
    with http_mod.discovery():
        for path in ("search", "series", "latest"):
            with pytest.raises(HttpError) as exc:
                c.get(f"https://x.example/{path}")
            assert exc.value.blocked
        assert len(c.session.calls) == 1
        assert sleeps == []
        now[0] += http_mod.BLOCK_PAUSE
        assert c.get("https://x.example/series").text == "ok"
    assert c._block_streak == 0


def test_discovery_respects_retry_after_without_holding_other_sites_up(sleeps):
    c = client([Resp(429, headers={"Retry-After": "90"})])
    with http_mod.discovery():
        for _ in range(2):
            with pytest.raises(HttpError) as exc:
                c.get("https://x.example/search")
            assert exc.value.status == 429
    assert sleeps == []
    assert len(c.session.calls) == 1
