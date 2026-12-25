"""Memory efficiency regressions: streaming CBZ, idle session/cache eviction, lean queries."""

from __future__ import annotations

import gzip
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ImageHttp, image_bytes
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import downloader, forecast, librarylist, memory, stats
from manhuascraper.db import Chapter, DownloadState, Series, SeriesExtra
from manhuascraper.service import MonitorMode
from manhuascraper.sources.base import ChapterInfo, PageInfo, SeriesStatus, Source, SourceError
from manhuascraper.sources.hentara import Hentara, INDEX_MAX_AGE
from manhuascraper.sources.http import HttpClient
from manhuascraper.web import create_app


# ------------------------------------------------------------------ streaming CBZ downloader


class _SlowFirstPageSite(Source):
    key = "slowfirst"
    name = "SlowFirst"
    base_url = "https://slowfirst.example"
    rate_limit = 0
    download_pages = 3

    def __init__(self, count: int, gate: threading.Event, started_zero: threading.Event) -> None:
        super().__init__(ImageHttp())
        self.pages = [PageInfo(i, f"https://slowfirst.example/{i}.png") for i in range(count)]
        self.gate = gate
        self.started_zero = started_zero
        self.fetched: list[int] = []
        self._lock = threading.Lock()
        self.http.get = self._get  # type: ignore[method-assign]

    def _get(self, url: str, headers=None, **kw):
        idx = int(url.rsplit("/", 1)[1].split(".")[0])
        with self._lock:
            self.fetched.append(idx)
        if idx == 0:
            self.started_zero.set()
            self.gate.wait(timeout=5)
        return type("R", (), {"content": image_bytes((idx % 255, 10, 20))})()

    def search(self, query: str, page: int = 1):
        return []

    def get_series(self, series_id: str):
        raise NotImplementedError

    def get_pages(self, chapter: ChapterInfo):
        return self.pages


def test_downloader_bounds_in_flight_pages_and_streams_in_order(tmp_path):
    """A stalled early page must not let the rest of a long chapter pile up in RAM."""
    gate = threading.Event()
    started_zero = threading.Event()
    src = _SlowFirstPageSite(30, gate, started_zero)
    dl = downloader.Downloader(tmp_path)
    series = Series(id=1, title="LongStrip", folder="LongStrip", authors=[], artists=[], genres=[])
    ch = Chapter(id=1, series_id=1, number=1.0, title=None, locked=False)
    info = ChapterInfo("slowfirst", "s", "1", 1.0)

    out: list[tuple] = []
    err: list[BaseException] = []

    def run():
        try:
            out.append(dl.download_chapter(src, series, ch, info, workers=3))
        except BaseException as exc:
            err.append(exc)

    t = threading.Thread(target=run)
    t.start()
    assert started_zero.wait(timeout=3)
    # Give worker threads time to hit the window cap (workers = 3).
    time.sleep(0.15)
    assert len(src.fetched) <= 3, f"Expected <= 3 pages fetched while page 0 stalled, got {len(src.fetched)}"
    gate.set()
    t.join(timeout=10)
    assert not err
    path, count = out[0]
    assert count == 30
    with zipfile.ZipFile(path) as zf:
        assert zf.namelist() == [f"{i:03d}.png" for i in range(1, 31)] + ["ComicInfo.xml"]


def test_downloader_cleans_up_part_file_on_write_error(tmp_path, monkeypatch):
    src = _SlowFirstPageSite(3, threading.Event(), threading.Event())
    src.gate.set()
    dl = downloader.Downloader(tmp_path)
    series = Series(id=1, title="ErrSeries", folder="ErrSeries", authors=[], artists=[], genres=[])
    ch = Chapter(id=1, series_id=1, number=1.0, title=None, locked=False)
    info = ChapterInfo("slowfirst", "s", "1", 1.0)

    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(zipfile.ZipFile, "writestr", boom)
    with pytest.raises(OSError, match="disk full"):
        dl.download_chapter(src, series, ch, info, workers=2)
    folder = tmp_path / "ErrSeries"
    assert not list(folder.glob("*.part")) and not list(folder.glob("*.cbz"))


# ------------------------------------------------------------------ idle HTTP session pruning


def test_http_client_prunes_idle_extra_sessions_but_keeps_primary(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("manhuascraper.sources.http.time.monotonic", lambda: now[0])

    closed = []

    class FakeSession:
        def __init__(self):
            self.headers = {}
            self.cookies = {}

        def request(self, method, url, **kw):
            return type("R", (), {"status_code": 200, "text": "ok", "headers": {}})()

        def close(self):
            closed.append(self)

    c = HttpClient(rate_limit=0, pool_size=4, idle_timeout=60.0)
    c.session.close()
    primary = FakeSession()
    c.session = primary
    c._idle = [primary]
    c._sessions = [primary]
    monkeypatch.setattr(c, "_new_session", FakeSession)

    barrier = threading.Barrier(4, timeout=5)
    orig_req = FakeSession.request

    def sync_req(self, method, url, **kw):
        barrier.wait()
        return orig_req(self, method, url, **kw)

    monkeypatch.setattr(FakeSession, "request", sync_req)
    threads = [threading.Thread(target=lambda: c.get("https://x.example/p")) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(c._sessions) == 4

    # Before timeout: nothing pruned.
    now[0] = 150.0
    assert c.prune_idle() == 0
    assert len(c._sessions) == 4

    # Past timeout: all 3 extra sessions closed, primary kept.
    now[0] = 161.0
    assert c.prune_idle() == 3
    assert c._sessions == [primary] and c._idle == [primary]
    assert len(closed) == 3 and primary not in closed


def test_status_endpoint_does_not_eagerly_create_image_http(library):
    src = library.source("demo")
    src._own_http = True
    src._image_http = None
    client = TestClient(create_app(library, start_background=False, auth=False))
    try:
        r = client.get("/api/status")
        assert r.status_code == 200
        assert src._image_http is None  # still lazy, not created by /api/status
    finally:
        src._own_http = False


# ------------------------------------------------------------------ filtered forecast / calendar


def test_calendar_detects_old_hiatus_and_preserves_undated_last_chapter(library, demo_site):
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    demo_site.state.chapters = [1.0, 2.0, 3.0]
    sid_old = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session.begin() as s:
        # Series 1: chapters > 500 days old -> beyond HISTORY=400d cutoff, must still detect HIATUS.
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid_old)):
            ch.published_at = now - timedelta(days=520 + int(ch.number) * 7)
        # Series 2: undated chapters only -> UNKNOWN with last_chapter = 5.0.
        s2 = Series(title="Undated", status=SeriesStatus.ONGOING, folder="Undated")
        s.add(s2)
        s.flush()
        sid_undated = s2.id
        s.add(Chapter(series_id=sid_undated, number=5.0, published_at=None, state=DownloadState.MISSING))
        # Series 3: completed series with a chapter inside the calendar window + old chapters.
        s3 = Series(title="Completed", status=SeriesStatus.COMPLETED, folder="Completed")
        s.add(s3)
        s.flush()
        sid_done = s3.id
        s.add(Chapter(series_id=sid_done, number=1.0, published_at=now - timedelta(days=600),
                      state=DownloadState.DOWNLOADED))
        s.add(Chapter(series_id=sid_done, number=2.0, published_at=now - timedelta(days=2),
                      state=DownloadState.DOWNLOADED))

    cal = forecast.calendar(library, now - timedelta(days=7), now + timedelta(days=14), now)
    watch_by_id = {w["series_id"]: w for w in cal["watch"]}
    assert sid_old in watch_by_id
    assert watch_by_id[sid_old]["status"] == forecast.HIATUS
    assert watch_by_id[sid_old]["hiatus_source"] == "detected"
    assert watch_by_id[sid_old]["last_chapter"] == 3.0
    assert cal["counts"][forecast.UNKNOWN] == 1
    assert cal["counts"][forecast.ENDED] == 1
    released = [e for e in cal["entries"] if e["series_id"] == sid_done and e["kind"] == "released"]
    assert len(released) == 1 and released[0]["numbers"] == [2.0] and released[0]["downloaded"] == 1
    assert forecast.series_forecast(library, sid_undated, now)["last_chapter"] == 5.0


# ------------------------------------------------------------------ caches, sidecars & housekeeping


def test_librarylist_payload_stores_gzip_only_and_evicts_when_idle(library):
    library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    ll = librarylist.LibraryList(library)
    try:
        snap = ll.get(False)
        p = snap.payload()
        assert isinstance(p._gzip, bytes)
        assert gzip.decompress(p.gzipped) == p.body
        # Payload dict stays capped at MAX_PAYLOADS.
        for f in ("id", "title", "status", "type", "adult", "monitored"):
            snap.payload(None, (f,))
        assert len(snap._payloads) <= librarylist.MAX_PAYLOADS
        # Idle eviction drops the snapshot cleanly.
        assert ll.evict_idle(max_idle=9999) is False
        assert ll.evict_idle(max_idle=0) is True
        assert ll._snaps == {}
    finally:
        ll.close()


def test_stats_and_hentara_and_library_housekeep(library, monkeypatch):
    library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    stats.compute(library)
    cache = stats._cache_for(library)
    assert cache._snap is not None
    assert stats.evict_idle(max_idle=0) >= 1
    assert cache._snap is None

    h = Hentara()
    h._index = [{"slug": "a", "title": "A"}]
    h._index_at = time.monotonic() - INDEX_MAX_AGE - 1
    assert h.prune_cache() is True and h._index is None
    h.close()

    res = library.housekeep(max_idle=0)
    assert "closed_sessions" in res and "pruned_caches" in res
    assert isinstance(memory.trim(collect=False), bool)


def test_claim_short_circuits_when_all_sites_busy_but_still_handles_unsited_chapters(library):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}})
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session.begin() as s:
        chs = {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}
        chs[1.0].state = chs[2.0].state = DownloadState.QUEUED
        # Add a queued chapter with no releases at all (lower number so demo chapters come first).
        dead = Chapter(series_id=sid, number=0.5, state=DownloadState.QUEUED)
        s.add(dead)
        s.flush()
        dead_id = dead.id

    first = library._claim()
    assert first is not None and first[3] == "demo"  # demo is now full (1/1)
    # Chapter 50 has no site: still claimed even though demo is full, so it can fail cleanly.
    second = library._claim()
    assert second is not None and second[0].id == dead_id and second[3] is None
    # Now only chapter 2 (on demo) remains while demo is full -> None via fast path.
    assert library._claim() is None
    library._run_download(*second)
    library._run_download(*first)
    with library.Session() as s:
        assert s.get(Chapter, dead_id).state == DownloadState.FAILED


def test_delete_series_cleans_tracking_dicts_and_metadata_marks_sidecars(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    library._series_lock(sid)
    library._series_site[sid] = "demo"
    library.sidecars._dirty.clear()
    library.update_series(sid, adult=True)
    assert sid in library.sidecars._dirty

    library.delete_series(sid)
    assert sid not in library._series_locks
    assert sid not in library._series_site
