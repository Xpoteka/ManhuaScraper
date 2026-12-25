"""Latest releases (4.4.0): feeds of the sites, the job that adds new series, and the parsers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import DemoSite, drain
from fastapi.testclient import TestClient
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from sqlalchemy import select

from manhuascraper.db import Chapter, DownloadState, LatestSeries, LatestState, Series
from manhuascraper.indexers.base import IndexerSummary
from manhuascraper.latest import GB, mangaupdates_id
from manhuascraper.sources.base import LatestUpdate
from manhuascraper.web import create_app

NOW = datetime.now(timezone.utc)


@pytest.fixture
def feed(library, tmp_path, monkeypatch):
    """The demo site gets a latest-updates feed whose content a test sets; the library a latest folder."""
    latest_dir = tmp_path / "latest"
    library.settings.latest_dir = latest_dir
    library.downloader.latest_dir = latest_dir
    library.app_settings.latest_enabled = True
    library.app_settings.latest_min_free_gb = 0
    shown: list[LatestUpdate] = []
    monkeypatch.setattr(DemoSite, "has_latest", True, raising=False)
    monkeypatch.setattr(DemoSite, "latest", lambda self, since, max_pages=20: list(shown), raising=False)
    return shown


def update(numbers=(3.0,), **kw) -> LatestUpdate:
    base = dict(source="demo", series_id="tower", title="The Tower: Return?", numbers=list(numbers),
                updated_at=NOW, url="https://demo.example/series/tower")
    base.update(kw)
    return LatestUpdate(**base)


def rows(library):
    with library.Session() as session:
        return {(r.source, r.source_series_id): r for r in session.scalars(select(LatestSeries))}


def test_new_series_goes_to_the_latest_folder_with_only_new_chapters_queued(library, feed, tmp_path):
    feed.append(update([3.0]))
    counts = library.latest.run()
    assert counts["added"] == 1 and counts["queued"] == 1
    row = rows(library)[("demo", "tower")]
    assert row.state == LatestState.ADDED and row.series_id
    with library.Session() as session:
        s = session.get(Series, row.series_id)
        assert s.folder.startswith("@latest/") and s.in_latest and s.monitored
        states = {c.number: c.state for c in s.chapters}
        assert any(lk.source == "demo" and lk.source_series_id == "tower" for lk in s.links)
    assert states[3.0] == DownloadState.QUEUED
    assert states[1.0] == states[2.0] == DownloadState.MISSING  # back catalogue stays out

    drain(library)
    with library.Session() as session:
        ch = session.scalar(select(Chapter).where(Chapter.series_id == row.series_id, Chapter.number == 3.0))
    assert ch.state == DownloadState.DOWNLOADED and ch.file_path.startswith("@latest/")
    assert (tmp_path / "latest" / ch.file_path[len("@latest/"):]).is_file()
    assert not list((tmp_path / "library").glob("*/*.cbz"))  # nothing in the library itself


def test_older_chapters_too_queues_the_whole_series_when_added(library, feed):
    library.app_settings.latest_backfill = True
    feed.append(update([3.0]))
    counts = library.latest.run()
    assert counts["added"] == 1 and counts["queued"] == 3
    with library.Session() as session:
        s = session.get(Series, rows(library)[("demo", "tower")].series_id)
        states = {c.number: c.state for c in s.chapters}
    assert states[1.0] == states[2.0] == states[3.0] == DownloadState.QUEUED


def test_a_series_already_in_the_library_is_left_to_the_normal_check(library, feed):
    sid = library.add_series("1", monitor="none")
    feed.append(update([3.0]))
    counts = library.latest.run()
    assert counts["existing"] == 1 and counts["added"] == 0
    row = rows(library)[("demo", "tower")]
    assert row.state == LatestState.EXISTING and row.series_id == sid
    with library.Session() as session:
        assert not session.get(Series, sid).in_latest


def test_bulk_uploads_raws_and_machine_translations_are_skipped(library, feed):
    feed.extend([update([float(n) for n in range(1, 30)]),
                 update(series_id="raw", title="Raw thing", raw=True),
                 update(series_id="mtl", title="MTL thing", machine_translated=True)])
    counts = library.latest.run()
    assert counts["skipped"] == 3 and counts["added"] == 0
    notes = {k[1]: r.note for k, r in rows(library).items()}
    assert "bulk upload of 29" in notes["tower"]
    assert notes["raw"].startswith("untranslated") and notes["mtl"] == "machine translation"
    with library.Session() as session:
        assert session.scalar(select(Series.id)) is None

    # Next time the site shows one normal new chapter: added then.
    feed.clear()
    feed.append(update([30.0]))
    library.app_settings.latest_bulk_limit = 5
    assert library.latest.run()["added"] == 1


def test_titles_no_indexer_knows_are_not_downloaded_and_retried_a_week_later(library, feed, demo_indexer):
    demo_indexer.state.results = []
    feed.append(update([3.0]))
    assert library.latest.run()["unmatched"] == 1
    searches = len(demo_indexer.state.searches)
    feed[0] = update([4.0])
    library.latest.run()
    assert len(demo_indexer.state.searches) == searches  # not looked up again so soon
    with library.Session() as session:
        assert session.scalar(select(Series.id)) is None


def test_feeds_without_dates_do_not_repeat_series(library, feed):
    feed.append(update([3.0], updated_at=None))
    assert library.latest.run()["added"] == 1
    again = library.latest.run()
    assert again["added"] == again["existing"] == 0 and again["seen"] == 1


def test_feeds_without_numbers_queue_the_chapters_out_since_the_last_read(library, feed, monkeypatch):
    original = DemoSite.get_series

    def dated(self, series_id):
        d = original(self, series_id)
        for c in d.chapters:
            c.published_at = NOW - timedelta(days=30) if c.number < 3 else NOW - timedelta(hours=1)
        return d

    monkeypatch.setattr(DemoSite, "get_series", dated)
    feed.append(update([]))
    assert library.latest.run()["queued"] == 1  # chapter 3 (99 is locked)


def test_nothing_is_added_while_the_disk_is_short_of_space(library, feed, monkeypatch):
    library.app_settings.latest_min_free_gb = 10
    monkeypatch.setattr(library.latest, "free_bytes", lambda: 2 * GB)
    feed.append(update([3.0]))
    library.latest.run()
    assert library.latest.paused and "Paused" in library.latest.paused
    with library.Session() as session:
        assert session.scalar(select(Series.id)) is None


def test_without_a_separate_folder_series_go_into_the_library(library, monkeypatch):
    assert library.settings.latest_dir is None
    monkeypatch.setattr(DemoSite, "has_latest", True, raising=False)
    monkeypatch.setattr(DemoSite, "latest", lambda self, since, max_pages=20: [update([3.0])], raising=False)
    library.app_settings.latest_min_free_gb = 0
    assert library.latest.run()["added"] == 1
    with library.Session() as session:
        s = session.get(Series, rows(library)[("demo", "tower")].series_id)
        assert not s.folder.startswith("@latest/") and not s.in_latest
    assert library.latest.status()["into_library"] is True


def test_into_the_library_and_moving_the_latest_folder(library, feed, tmp_path):
    feed.append(update([3.0]))
    library.latest.run()
    drain(library)
    sid = rows(library)[("demo", "tower")].series_id
    with library.Session() as session:
        old_folder = session.get(Series, sid).folder
    old_dir = tmp_path / "latest" / old_folder[len("@latest/"):]
    assert any(old_dir.glob("*.cbz"))
    # from now on into the library
    library.app_settings.latest_into_library = True
    assert library.latest.status()["series_in_latest_folder"] == 1
    out = library.latest.move_to_library()
    assert out == {"moved": 1, "files": 1, "failed": 0}
    with library.Session() as session:
        s = session.get(Series, sid)
        assert not s.in_latest and s.folder
        ch = session.scalar(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0))
    assert ch.state == DownloadState.DOWNLOADED and not ch.file_path.startswith("@latest/")
    assert (tmp_path / "library" / ch.file_path).is_file()
    assert not old_dir.exists()
    assert library.latest.status()["series_in_latest_folder"] == 0
    # still a feed series: left out of the normal sweep, checked when the feed shows it
    library.refresh_series(sid)
    assert library.refresh_all() == 0


def test_18_plus_can_be_left_out(library, feed):
    library.app_settings.latest_include_adult = False
    feed.append(update([3.0], adult=True))
    assert library.latest.run()["skipped"] == 1


def test_types_not_followed_are_skipped(library, feed):
    library.app_settings.latest_kinds = ["manga"]  # the demo index says Manhwa
    feed.append(update([3.0]))
    assert library.latest.run()["skipped"] == 1


def test_the_hourly_check_leaves_latest_series_to_the_feeds(library, feed, monkeypatch):
    feed.append(update([3.0]))
    library.latest.run()
    checked = []
    monkeypatch.setattr(library, "refresh_series", lambda sid, *a, **k: checked.append(sid) or 0)
    library.refresh_all()
    assert checked == []
    with library.Session.begin() as session:
        for s in session.scalars(select(Series)):
            s.last_checked_at = NOW - timedelta(days=8)
    library.refresh_all()
    assert len(checked) == 1


def test_a_new_chapter_of_a_latest_series_is_found_through_the_feed(library, feed):
    feed.append(update([3.0]))
    library.latest.run()
    DemoSite.state.chapters = [1.0, 2.0, 3.0, 4.0]
    feed[0] = update([4.0])
    assert library.latest.run()["queued"] == 1


def test_mangaupdates_ids_from_sites():
    assert mangaupdates_id("dvqp8cg") == str(int("dvqp8cg", 36))
    assert mangaupdates_id("https://www.mangaupdates.com/series/dvqp8cg") == str(int("dvqp8cg", 36))
    assert mangaupdates_id("11516325893") == "11516325893"
    assert mangaupdates_id("151234") is None  # an id of MangaUpdates' old site
    assert mangaupdates_id("") is None


def test_api(library, feed):
    client = TestClient(create_app(library, start_background=False, auth=False))
    st = client.get("/api/latest").json()
    assert st["enabled"] and st["folder"].endswith("latest")
    assert any(s["key"] == "demo" and s["followed"] for s in st["sites"])
    assert client.put("/api/settings", json={"latest_interval_minutes": 5}).status_code == 400
    assert client.put("/api/settings", json={"latest_kinds": ["comics"]}).status_code == 400
    assert client.put("/api/settings", json={"latest_skip_sources": ["demo"], "latest_kinds": ["manhwa"]}).status_code == 200
    assert library.app_settings.latest_skip_sources == ["demo"]
    assert library.latest.sites() == []
    client.put("/api/settings", json={"latest_skip_sources": []})
    feed.append(update([3.0]))
    library.latest.run()
    items = client.get("/api/latest/items?state=added").json()
    assert items["total"] == 1 and items["items"][0]["series_id"]
    assert client.get("/api/latest/items?state=nope").status_code == 400


def test_api_moves_the_latest_folder_into_the_library(library, feed):
    client = TestClient(create_app(library, start_background=False, auth=False))
    assert client.put("/api/settings", json={"latest_into_library": True}).status_code == 200
    assert library.app_settings.latest_into_library is True
    r = client.post("/api/latest/move-to-library")
    assert r.status_code == 200 and r.json()["started"] in (True, False)
    library.latest.move_to_library()  # wait for it
    assert client.get("/api/latest").json()["into_library"] is True


def test_api_move_needs_a_separate_folder(library):
    client = TestClient(create_app(library, start_background=False, auth=False))
    assert client.post("/api/latest/move-to-library").status_code == 400
    assert client.put("/api/settings", json={"latest_enabled": True}).status_code == 200


# ---------------------------------------------------------------- parsers


def test_comizy_latest():
    from manhuascraper.sources.comizy import Comizy

    since = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    chapters = [{"name": "Chapter 78", "slug": "chapter-78", "date": "2026-12-10T14:55:12.000Z"},
                {"name": "Chapter 77", "slug": "chapter-77", "date": "2026-12-09T14:55:12.000Z"}]
    props = {"items": [
        {"name": "Barbarian", "slug": "barbarian", "updatedAt": "2026-12-10T14:55:12.000Z", "isAdult": False,
         "isRaw": False, "isMtl": True, "altNames": [{"name": "Surviving as a Barbarian"}],
         "latestChapters": json.dumps(chapters), "cover": "https://x/c.webp"},
        {"name": "Old", "slug": "old", "updatedAt": "2026-12-10T01:00:00.000Z", "latestChapters": []},
    ], "pagination": {"has_next": True}}
    ups, older = Comizy(http=object()).parse_latest(props, since)
    assert older and len(ups) == 1
    u = ups[0]
    assert (u.series_id, u.numbers, u.machine_translated, u.alt_titles) == ("barbarian", [78.0], True, ["Surviving as a Barbarian"])


def test_mangadex_latest():
    from manhuascraper.sources.mangadex import MangaDex

    manga = {"id": "m1", "type": "manga", "attributes": {
        "title": {"ja-ro": "Houkago"}, "altTitles": [{"en": "After School"}], "originalLanguage": "ko",
        "contentRating": "erotica", "links": {"mu": "n38y03r"}}}

    def ch(n, ext=None, publish="2026-12-10T10:00:00+00:00"):
        return {"attributes": {"chapter": n, "externalUrl": ext, "publishAt": publish,
                               "readableAt": "2026-12-10T10:00:00+00:00"}, "relationships": [manga]}

    items = [ch("73"), ch("72.5"), ch("74", ext="https://elsewhere"), ch("75", publish="2037-01-01T00:00:00+00:00"), ch(None)]
    ups = MangaDex(http=object()).parse_latest(items, now=datetime(2026, 12, 11, tzinfo=timezone.utc))
    assert len(ups) == 1
    u = ups[0]
    assert u.numbers == [72.5, 73.0] and u.kind == "manhwa" and u.adult
    assert u.ids == {"mangadex": "m1", "mangaupdates": "n38y03r"} and u.alt_titles == ["After School"]


def test_asura_latest():
    from manhuascraper.sources.asurascans import AsuraScans

    since = datetime(2026, 12, 10, tzinfo=timezone.utc)
    items = [
        {"slug": "a", "title": "A", "type": "manhwa", "updated_at": "2026-12-10T14:00:00Z", "last_chapter_at": "2026-12-10T13:00:00Z"},
        {"slug": "b", "title": "B", "updated_at": "2026-12-10T12:00:00Z", "last_chapter_at": "2026-12-01T13:00:00Z"},
        {"slug": "c", "title": "C", "updated_at": "2026-12-09T12:00:00Z", "last_chapter_at": "2026-12-09T12:00:00Z"},
    ]
    ups, done = AsuraScans(http=object()).parse_latest(items, since)
    assert done and [u.series_id for u in ups] == ["a"] and ups[0].kind == "manhwa" and ups[0].numbers == []


MANGAHUB_UPDATES = """<div class="media-manga media"><div class="media-left"><a href="https://mangahub.io/manga/the-return-of-the-scorned-genius"><img loading="lazy" width="80" src="https://thumb.mghcdn.com/mrc/the-return.JPEG" alt="x" class="manga-thumb list-item-thumb"></a></div><div class="media-body"><h4 class="media-heading"><span class="label label-new manga-label-small">N</span><a href="https://mangahub.io/manga/the-return-of-the-scorned-genius">The Return of the Scorned Genius</a><div class="_17ZQ-"><div><button class="_1bouj"><i class="icon-not-love"></i></button><span class="hidden"></span></div></div></h4><span><a href="https://mangahub.io/chapter/the-return-of-the-scorned-genius/chapter-35">#<!-- -->35</a> <!-- -->chapters published <!-- -->(Ongoing)</span><p class="_12-Zw"><a href="https://mangahub.io/genre/action" class="label genre-label">Action</a></p></div></div>
<div class="media-manga media"><div class="media-left"></div><div class="media-body"><h4 class="media-heading"><a href="https://mangahub.io/manga/trash-of-the-count-s-family">Trash Of The Count&#x27;S Family</a></h4><span><a href="https://mangahub.io/chapter/trash-of-the-count-s-family/chapter-198.5">#198.5</a> chapters published</span><p class="_12-Zw"></p></div></div>"""


def test_mangahub_latest():
    from manhuascraper.sources.mangahub import MangaHub

    ups = MangaHub(http=object()).parse_latest(MANGAHUB_UPDATES)
    assert [(u.series_id, u.title, u.numbers) for u in ups] == [
        ("the-return-of-the-scorned-genius", "The Return of the Scorned Genius", [35.0]),
        ("trash-of-the-count-s-family", "Trash Of The Count'S Family", [198.5]),
    ]
    assert ups[0].cover_url.startswith("https://thumb.mghcdn.com/")


def test_pornhwareader_latest():
    from manhuascraper.sources.pornhwareader import PornhwaReader

    html = """<main><ol><li><article><div><img src="https://media.pornhwareader.com/covers/a.webp"/></div>
      <h3><a href="/series/3248/the-rotten">The Rotten</a></h3><ul>
      <li><a href="/series/3248/the-rotten/chapter-88">Chapter 88</a><time dateTime="2026-12-10T14:35:05.000Z">20m ago</time></li>
      <li><a href="/series/3248/the-rotten/chapter-87">Chapter 87</a><time dateTime="2026-12-01T08:20:05.000Z">Dec 1</time></li></ul></article></li>
      <li><article><h3><a href="/series/9/old">Old</a></h3><ul><li><a href="/series/9/old/chapter-5">Chapter 5</a><time dateTime="2026-11-01T00:00:00.000Z">Nov 1</time></li></ul></article></li></ol></main>"""
    ups, newest = PornhwaReader(http=object()).parse_latest(html, datetime(2026, 12, 10, tzinfo=timezone.utc))
    assert [(u.series_id, u.numbers, u.adult) for u in ups] == [("3248", [88.0], True)]
    assert newest == datetime(2026, 12, 10, 14, 35, 5, tzinfo=timezone.utc)


def test_hentara_latest():
    from manhuascraper.sources.hentara import Hentara

    comics = [{"slug": "set-it", "title": "Set It", "latest_episode": 123, "latest_episode_date": "2026-12-07T15:09:45.505Z"},
              {"slug": "old", "title": "Old", "latest_episode": 3, "latest_episode_date": "2026-11-01T00:00:00Z"}]
    ups = Hentara(http=object()).parse_latest(comics, datetime(2026, 12, 7, tzinfo=timezone.utc))
    assert [(u.series_id, u.numbers) for u in ups] == [("set-it", [123.0])]


def test_webtoons_latest():
    from manhuascraper.sources.webtoons import Webtoons

    html = """<ul class="webtoon_list"><li><a href="https://www.webtoons.com/en/fantasy/osora/list?title_no=6202" class="link" data-title-no="6202">
      <div class="image_wrap"><img src="https://x/a.jpg"><div class="badge_area"><span class="badge_up2">UP</span></div></div>
      <div class="info_text"><strong class="title">Osora</strong></div></a></li>
      <li><a href="https://www.webtoons.com/en/romance/x/list?title_no=1" data-title-no="1"><div class="badge_area"></div><strong class="title">Quiet</strong></a></li></ul>"""
    cookies = type("Http", (), {"set_cookie": lambda self, *a: None})()
    ups = Webtoons(http=cookies).parse_latest(HTMLParser(html))
    assert [(u.series_id, u.title, u.numbers) for u in ups] == [("6202", "Osora", [])]


def test_hentai20_latest():
    from manhuascraper.sources.hentai20 import Hentai20

    html = """<div class="listupd"><div class="bs"><div class="bsx"><a href="https://hentai20.io/manga/mind-control/" title="Mind Control">
      <img src="https://hentai20.io/wp-content/uploads/2026/03/mind-control-193x278.jpg"><div class="tt"> Mind Control </div>
      <div class="epxs">Chapter 56</div></a></div></div>
      <div class="bs"><div class="bsx"><a href="https://hentai20.io/manga/x-raw/" title="X Raw"><div class="tt">X Raw</div><div class="epxs">Chapter 2</div></a></div></div></div>"""
    ups = Hentai20(http=object()).parse_latest(html)
    assert [(u.series_id, u.numbers) for u in ups] == [("mind-control", [56.0])]
    assert ups[0].cover_url.endswith("mind-control.jpg")


def test_fast_feed_runs_again_while_other_feed_is_busy(library, feed, second_site, monkeypatch):
    import threading
    from manhuascraper.latest import Counts, LatestReleases

    finished = threading.Event()
    calls = []
    monkeypatch.setattr(LatestReleases, "interval", property(lambda self: timedelta(milliseconds=50)))

    def read(key):
        calls.append(key)
        if key == "demo":
            assert finished.wait(3)
        elif calls.count("demo2") == 2:
            finished.set()
        return Counts(seen=1)

    monkeypatch.setattr(library.latest, "read_site", read)
    assert library.latest.run(scheduled=True)["seen"] == 3
    assert calls.count("demo") == 1 and calls.count("demo2") == 2


def test_two_feeds_discover_same_title_once(library, feed, second_site, monkeypatch):
    import threading

    barrier = threading.Barrier(2, timeout=3)

    def find(up):
        barrier.wait()
        return "demoidx", "1", "Manhwa"

    monkeypatch.setattr(library.latest, "_find", find)
    monkeypatch.setattr(second_site, "latest", lambda self, since: [update(source="demo2", series_id="tower-two")])
    feed.append(update())
    counts = library.latest.run()
    assert counts["added"] == counts["existing"] == 1
    assert counts["failed"] == 0
    assert len({r.series_id for r in rows(library).values()}) == 1


def test_failed_feed_match_retries_when_chapter_number_is_unchanged(library, feed, monkeypatch):
    feed.append(update())
    with monkeypatch.context() as patch:
        def fail(up):
            raise RuntimeError("temporary outage")
        patch.setattr(library.latest, "_find", fail)
        assert library.latest.run()["failed"] == 1
    result = library.latest.run()
    assert result["added"] == result["queued"] == 1
    assert library.latest.run()["added"] == 0
