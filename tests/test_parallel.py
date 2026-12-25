"""Faster downloads: several chapters and page images at once, with per-site limits."""

from __future__ import annotations

import threading
import time

import pytest
from conftest import FakeResponse, image_bytes
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper.db import Chapter, DownloadState
from manhuascraper.service import MAX_WORKERS, MonitorMode
from manhuascraper.web import create_app


def chapters(lib, sid):
    with lib.Session() as s:
        return {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}


def queue(lib, sid, numbers):
    ids = {n: c.id for n, c in chapters(lib, sid).items()}
    for n in numbers:  # one by one, so the queue order is this order
        lib.set_chapters_state([ids[n]], True)


# ------------------------------------------------------------------ pages


def test_pages_of_a_chapter_download_at_the_same_time(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    http = library.source("demo").http
    together = threading.Barrier(3, timeout=5)
    plain = http.get

    def get(url, headers=None, **kw):
        if url.endswith(".png") and "/1/" in url:
            together.wait()  # only passes when all 3 pages are in flight at once
        return plain(url, headers, **kw)

    http.get = get
    queue(library, sid, [1.0])
    assert library.process_one()
    ch = chapters(library, sid)[1.0]
    assert ch.state == DownloadState.DOWNLOADED and ch.page_count == 3


def test_one_bad_page_fails_the_chapter_and_leaves_no_partial_file(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    library.source("demo").http.fail_urls.add("https://demo.example/1/1.png")
    library.app_settings.retry_failed = False
    queue(library, sid, [1.0])
    library.process_one()
    assert chapters(library, sid)[1.0].state == DownloadState.FAILED
    folder = library.settings.library_dir / "The Tower Return"
    assert not list(folder.glob("*.part")) and not list(folder.glob("*.cbz"))


def test_pages_limit_of_one_fetches_one_after_another(library):
    library.save_app_settings(download_limits={"demo": {"pages": 1}})
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    http = library.source("demo").http
    inflight, most = [0], [0]
    lock = threading.Lock()
    plain = http.get

    def get(url, headers=None, **kw):
        with lock:
            inflight[0] += 1
            most[0] = max(most[0], inflight[0])
        time.sleep(0.01)
        try:
            return plain(url, headers, **kw)
        finally:
            with lock:
                inflight[0] -= 1

    http.get = get
    queue(library, sid, [1.0])
    library.process_one()
    assert most[0] == 1 and library.source("demo").download_pages == 1


# ------------------------------------------------------------------ chapters and sites


def test_a_busy_site_does_not_hold_up_the_others(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}}, use_free_sites=False)
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [4.0, 3.0, 2.0, 1.0])  # 1-3 come from demo first, 4 only from demo2
    # (no release dates here: the newest queued goes first, so the queue runs 1, 2, 3, 4)

    first = library._claim()
    second = library._claim()
    assert (first[0].number, first[3]) == (1.0, "demo")
    assert (second[0].number, second[3]) == (4.0, "demo2")  # 2 and 3 wait for demo
    assert library._claim() is None
    assert set(library.active) == {first[0].id, second[0].id}

    library._run_download(*first)  # demo has a free slot again
    third = library._claim()
    assert (third[0].number, third[3]) == (2.0, "demo")
    library._run_download(*second)
    library._run_download(*third)
    assert not library.active and not +library._busy


def test_a_chapter_starts_from_the_next_site_when_its_first_is_busy(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}, "demo2": {"chapters": 1}},
                              one_site_per_series=False)
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [4.0, 3.0, 2.0, 1.0])  # the queue runs 1, 2, 3, 4; demo2 has 2-4

    first = library._claim()
    second = library._claim()
    assert (first[0].number, first[3]) == (1.0, "demo")
    assert (second[0].number, second[3]) == (2.0, "demo2")  # demo is full: 2 goes to demo2
    assert library._claim() is None  # both sites full

    library._run_download(*second)
    ch = chapters(library, sid)[2.0]
    assert ch.state == DownloadState.DOWNLOADED and ch.downloaded_from == "demo2"
    library._run_download(*first)
    assert not library.active and not +library._busy


def test_a_series_stays_on_the_site_it_was_downloaded_from(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}, "demo2": {"chapters": 2}})
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [1.0])
    library._run_download(*library._claim())  # chapter 1 from demo: the series' site now
    queue(library, sid, [3.0, 2.0])
    first = library._claim()
    assert (first[0].number, first[3]) == (2.0, "demo")
    assert library._claim() is None  # 3 waits for demo, though demo2 is free and has it
    library._run_download(*first)
    assert library._claim()[3] == "demo"


def test_one_site_per_series_can_be_turned_off(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}}, one_site_per_series=False)
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [1.0])
    library._run_download(*library._claim())
    queue(library, sid, [3.0, 2.0])
    assert [library._claim()[3], library._claim()[3]] == ["demo", "demo2"]


def test_a_new_series_follows_the_site_its_first_chapter_started_on(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}, "demo2": {"chapters": 2}})
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [3.0, 2.0])  # nothing downloaded yet; both sites have 2 and 3
    first = library._claim()
    assert (first[0].number, first[3]) == (2.0, "demo")
    assert library._claim() is None  # 3 follows chapter 2's site, demo, which is full


def test_a_pinned_chapter_waits_for_its_site(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}})
    sid = library.add_series("1", MonitorMode.NONE)
    ids = {n: c.id for n, c in chapters(library, sid).items()}
    library.pin_source(ids[2.0], "demo")
    queue(library, sid, [2.0, 1.0])

    first = library._claim()
    assert (first[0].number, first[3]) == (1.0, "demo")
    assert library._claim() is None  # 2 is pinned to demo, which is full
    library._run_download(*first)
    assert library._claim()[3] == "demo"


def test_the_site_a_chapter_started_from_is_tried_first(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 1}}, one_site_per_series=False)
    sid = library.add_series("1", MonitorMode.NONE)
    queue(library, sid, [3.0, 2.0])
    first, second = library._claim(), library._claim()
    assert second[3] == "demo2"
    demo_http = library.source("demo").http
    asked = []
    plain = demo_http.get
    demo_http.get = lambda url, *a, **kw: asked.append(url) or plain(url, *a, **kw)
    library._run_download(*second)
    assert asked == []  # demo (busy, first in order) was not asked for chapter 3
    library._run_download(*first)


def test_saved_limits_keep_only_what_differs_from_the_defaults(library):
    d = library.download_limits()["demo"]
    library.save_app_settings(download_limits={"demo": {**d, "pages": 2}})
    assert library.app_settings.download_limits == {"demo": {"pages": 2}}
    assert library.download_limits()["demo"] == {**d, "pages": 2}


def test_old_default_limits_are_forgotten_once(tmp_path):
    import json

    from manhuascraper.config import Settings
    from manhuascraper.service import Library

    data = tmp_path / "config"
    data.mkdir()
    old = {"chapters": 3, "pages": 4, "images_per_second": 10.0}
    (data / "settings.json").write_text(json.dumps({"download_limits": {
        "comizy": old, "mangahub": {**old, "pages": 8}}}))
    lib = Library(Settings(data_dir=data, library_dir=tmp_path / "library"))
    assert lib.app_settings.download_limits == {"mangahub": {**old, "pages": 8}}
    assert lib.download_limits()["comizy"] == {"chapters": 5, "pages": 6, "images_per_second": 20.0}
    saved = json.loads((data / "settings.json").read_text())
    assert saved["limits_version"] == 1 and "comizy" not in saved["download_limits"]
    lib.stop()


def test_workers_download_the_whole_queue_in_parallel(library, second_site):
    library.save_app_settings(download_limits={"demo": {"chapters": 2}, "demo2": {"chapters": 2}})
    assert library.wanted_workers() == 4
    sid = library.add_series("1", MonitorMode.NONE)
    DemoSite = type(library.source("demo"))
    DemoSite.state.pages_per_chapter = 5
    queue(library, sid, [1.0, 2.0, 3.0, 4.0])
    seen = []
    for key in ("demo", "demo2"):
        http = library.source(key).http
        plain = http.get

        def get(url, headers=None, _plain=plain, **kw):
            time.sleep(0.02)
            seen.append(len(library.active))
            return _plain(url, headers, **kw)

        http.get = get
    library.start()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if all(c.state == DownloadState.DOWNLOADED for n, c in chapters(library, sid).items() if n != 99.0):
            break
        time.sleep(0.05)
    assert all(c.state == DownloadState.DOWNLOADED for n, c in chapters(library, sid).items() if n != 99.0)
    assert max(seen) >= 2  # several chapters were downloading at the same time
    speed = library.download_speed()
    assert speed["chapters_per_hour"] > 0 and speed["bytes_per_second"] > 0


def test_worker_count_follows_the_settings(library, second_site):
    assert library.wanted_workers() == 10  # 5 + 5 by default (4.9.0)
    library.save_app_settings(download_limits={"demo": {"chapters": 10}, "demo2": {"chapters": 10}})
    assert library.wanted_workers() == 20
    library.app_settings.disabled_sources = [*library.app_settings.disabled_sources, "demo2"]
    assert library.wanted_workers() == 10
    assert MAX_WORKERS >= 20


def test_limits_are_clamped_and_applied_to_the_site(library):
    library.save_app_settings(download_limits={"demo": {"chapters": 99, "pages": 0, "images_per_second": 4}})
    lim = library.download_limits()["demo"]
    assert lim == {"chapters": 10, "pages": 1, "images_per_second": 4.0}
    src = library.source("demo")
    assert (src.download_chapters, src.download_pages, src.image_rate_limit) == (10, 1, 4.0)


# ------------------------------------------------------------------ API


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


def test_settings_api_reads_and_writes_download_limits(client, library):
    s = client.get("/api/settings").json()
    assert s["download_limits"]["demo"] == {"chapters": 5, "pages": 6, "images_per_second": 20.0}
    assert s["download_limit_ranges"]["pages"] == {"min": 1, "max": 16}
    r = client.put("/api/settings", json={"download_limits": {"demo": {"chapters": 7, "pages": 8, "images_per_second": 30}}})
    assert r.status_code == 200, r.text
    assert r.json()["download_limits"]["demo"] == {"chapters": 7, "pages": 8, "images_per_second": 30.0}
    assert library.source("demo").image_rate_limit == 30.0


@pytest.mark.parametrize("body", [
    {"nope": {"chapters": 1}},
    {"demo": {"chapters": 0}},
    {"demo": {"images_per_second": 500}},
    {"demo": {"speed": 3}},
])
def test_settings_api_rejects_bad_download_limits(client, body):
    r = client.put("/api/settings", json={"download_limits": body})
    assert r.status_code == 400


def test_queue_and_status_show_every_active_download(client, library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    queue(library, sid, [1.0, 2.0])
    a, b = library._claim(), library._claim()
    q = client.get("/api/queue").json()
    assert [x["chapter_id"] for x in q["active"]] == [a[0].id, b[0].id]
    assert q["current"]["chapter_id"] == a[0].id and q["speed"]["chapters_per_hour"] == 0
    st = client.get("/api/status").json()
    assert len(st["downloads"]) == 2 and st["slowed_down"] == {"demo": 0}
    library._run_download(*a)
    library._run_download(*b)
    assert client.get("/api/queue").json()["active"] == []


def test_real_client_gets_an_image_pool(monkeypatch):
    from manhuascraper.sources.mangahub import MangaHub

    src = MangaHub()
    try:
        assert src.image_http is not src.http
        assert src.image_http._pool_size == src.download_chapters * src.download_pages
        src.configure_downloads(2, 5, 7)
        assert src.image_http._pool_size == 10 and src.image_http.limiter.interval == pytest.approx(1 / 7)
    finally:
        src.close()


def test_fetch_uses_the_image_client(library):
    src = library.source("demo")
    calls = []

    class Img:
        def get(self, url, headers=None, **kw):
            calls.append(url)
            return FakeResponse(image_bytes())

    src._own_http = True
    src._image_http = Img()
    try:
        library.downloader.fetch_image(src, type("P", (), {"url": "https://cdn.example/1.png", "headers": {}, "tiles": None})())
    finally:
        src._own_http, src._image_http = False, None
    assert calls == ["https://cdn.example/1.png"]


def test_refresh_searches_sites_concurrently(library, second_site, monkeypatch):
    barrier = threading.Barrier(2, timeout=3)
    searched = set()

    def search(src, title, alts):
        barrier.wait()
        searched.add(src.key)
        return None, 0.0

    monkeypatch.setattr(library, "match_source", search)
    library.add_series("1")
    assert searched == {"demo", "demo2"}
