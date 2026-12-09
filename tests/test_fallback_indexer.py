"""MangaDex parsing, and series that the main indexer does not list."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import FakeResponse, ImageHttp
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import indexers
from manhuascraper.db import Event, IndexState, Series
from manhuascraper.indexers.base import Indexer, IndexerSeries, IndexerSummary
from manhuascraper.indexers.mangadex import MangaDex
from manhuascraper.service import MonitorMode
from manhuascraper.sources.base import SeriesStatus, SourceError
from manhuascraper.web import create_app

FIX = Path(__file__).parent / "fixtures"
DCC = "f137cc52-8535-4e2e-b79b-649a891f8551"


# ------------------------------------------------------------------ MangaDex parsing

class RecordedHttp:
    def __init__(self):
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("params")))
        name = "mangadex_search.json" if url.endswith("/manga") else "mangadex_manga.json"
        return FakeResponse(data=json.loads((FIX / name).read_text()))

    def close(self):
        pass


def test_mangadex_is_registered_as_the_default_fallback():
    assert isinstance(indexers.get("mangadex"), MangaDex)
    assert indexers.DEFAULT_FALLBACKS[0] == "mangadex"


def test_mangadex_search():
    http = RecordedHttp()
    res = MangaDex(http).search("Dungeon Crawler Carl")
    assert http.calls[0][2][0] == ("title", "Dungeon Crawler Carl")
    r = res[0]
    assert (r.indexer, r.indexer_id, r.title, r.year) == ("mangadex", DCC, "Dungeon Crawler Carl", "2025")
    assert r.url == f"https://mangadex.org/title/{DCC}"
    assert r.cover_url.startswith(f"https://uploads.mangadex.org/covers/{DCC}/") and r.cover_url.endswith(".jpg")
    assert r.type == "Comic" and r.latest_chapter is None
    assert r.description.startswith("You know what")


def test_mangadex_series():
    m = MangaDex(RecordedHttp()).get_series(DCC)
    assert m.authors == ["AETHON", "Matt Dinniman"] and m.artists == ["Laurel Pursuit"]
    assert m.status == SeriesStatus.ONGOING
    assert "Fantasy" in m.genres and "Monsters" in m.genres and "Long Strip" not in m.genres
    with pytest.raises(SourceError):
        MangaDex(RecordedHttp()).get_series("12345")


def test_mangadex_titles_types_and_links():
    md = MangaDex(RecordedHttp())
    s = md.parse_summary({"id": DCC, "attributes": {
        "title": {"ko": "던전"}, "originalLanguage": "ko", "lastChapter": "120",
        "altTitles": [{"ko": "던전"}, {"ko-ro": "Deonjeon"}, {"en": "The Dungeon"}]}})
    assert s.title == "던전" and s.alt_titles == ["The Dungeon", "Deonjeon"]
    assert s.type == "Manhwa" and s.latest_chapter == 120
    assert md.id_from_url(f"https://mangadex.org/title/{DCC}/dungeon-crawler-carl") == DCC
    assert md.id_from_url("https://mangadex.org/titles") is None
    assert md.id_from_url("https://example.com/title/" + DCC) is None


def test_mangadex_error_answer():
    class Http(RecordedHttp):
        def request(self, method, url, **kw):
            return FakeResponse(data={"result": "error", "errors": [{"detail": "Manga not found"}]})
    with pytest.raises(SourceError, match="Manga not found"):
        MangaDex(Http()).get_series(DCC)


# ------------------------------------------------------------------ fallback in the library

class FallbackIndexer(Indexer):
    key = "demofb"
    name = "Fallback Index"
    base_url = "https://fallback.example"
    rate_limit = 0
    results: list[IndexerSummary] = []
    searches: list[str] = []

    def __init__(self, http=None):
        super().__init__(http or ImageHttp())

    def search(self, query):
        FallbackIndexer.searches.append(query)
        return list(FallbackIndexer.results)

    def get_series(self, indexer_id):
        hit = next(r for r in FallbackIndexer.results if r.indexer_id == indexer_id)
        return IndexerSeries(self.key, hit.indexer_id, hit.title, hit.url, hit.cover_url, "From the fallback",
                             ["Fb Writer"], [], ["Fantasy"], hit.alt_titles, SeriesStatus.ONGOING, hit.type)

    def id_from_url(self, url):
        prefix = f"{self.base_url}/title/"
        return url[len(prefix):] if url.startswith(prefix) else None


@pytest.fixture
def fallback(library):
    FallbackIndexer.results = [IndexerSummary("demofb", "fb1", "The Tower: Return?", type="Comic",
                                              url="https://fallback.example/title/fb1")]
    FallbackIndexer.searches = []
    indexers._registry["demofb"] = FallbackIndexer
    library.app_settings.fallback_indexers = ["demofb", "not-installed"]
    yield FallbackIndexer
    indexers._registry.pop("demofb", None)


def series(lib, sid) -> Series:
    with lib.Session() as s:
        return s.get(Series, sid)


def test_series_missing_from_the_main_indexer_links_to_the_fallback(library, demo_indexer, fallback):
    demo_indexer.state.results = []
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    s = series(library, sid)
    assert s.index_state == IndexState.LINKED
    assert (s.indexer, s.indexer_id, s.description) == ("demofb", "fb1", "From the fallback")
    assert library.indexer_keys() == ["demoidx", "demofb"]
    with library.Session() as session:
        assert any("Linked" in e.message and "Fallback Index" in e.message for e in session.scalars(select(Event)))
    # Later refreshes read metadata from the fallback, not from the main indexer.
    FallbackIndexer.results[0].title = "Tower Return (new name)"
    library.refresh_series(sid, force_metadata=True)
    assert series(library, sid).title == "Tower Return (new name)"


def test_main_indexer_wins_when_it_has_the_series(library, demo_indexer, fallback):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).indexer == "demoidx"
    assert fallback.searches == []


def test_close_call_on_the_main_indexer_is_not_overruled_by_the_fallback(library, demo_indexer, fallback):
    demo_indexer.state.results = [IndexerSummary("demoidx", "1", "The Tower: Return?", type="Manhwa"),
                                  IndexerSummary("demoidx", "2", "The Tower: Return?", type="Manhwa")]
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.REVIEW
    assert fallback.searches == []


def test_series_waiting_for_a_match_is_looked_up_again_without_new_warnings(library, demo_indexer, fallback):
    demo_indexer.state.results = []
    fallback.results = []
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.REVIEW
    searched = len(fallback.searches)
    assert searched
    library.refresh_series(sid)  # looked up less than metadata_refresh_hours ago: no new search
    assert len(fallback.searches) == searched
    fallback.results = [IndexerSummary("demofb", "fb1", "The Tower: Return?")]
    library.refresh_series(sid, force_metadata=True)  # the Refresh button
    assert series(library, sid).indexer == "demofb"
    with library.Session() as session:
        assert sum("pick the right" in e.message for e in session.scalars(select(Event))) == 1


def test_broken_fallback_leaves_the_series_for_review(library, demo_indexer, fallback, monkeypatch):
    demo_indexer.state.results = []
    monkeypatch.setattr(FallbackIndexer, "search", lambda self, q: (_ for _ in ()).throw(SourceError("down")))
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.REVIEW


def test_use_site_details_clears_the_warning(library, demo_indexer, demo_site):
    demo_indexer.state.results = []
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.REVIEW
    library.unlink_indexer(sid)
    s = series(library, sid)
    assert s.index_state == IndexState.NONE and s.indexer is None and s.url is None
    library.refresh_series(sid, force_metadata=True)
    assert series(library, sid).index_state == IndexState.NONE  # never matched again on its own


# ------------------------------------------------------------------ API

@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


def test_api_searches_links_and_adds_from_the_fallback(client, library, demo_indexer, fallback):
    info = client.get("/api/indexer").json()
    assert [i["key"] for i in info["all"]] == ["demoidx", "demofb"]
    res = client.get("/api/indexer/search", params={"q": "tower", "indexer": "demofb"}).json()
    assert res[0]["indexer"] == "demofb" and res[0]["library_id"] is None
    assert client.get("/api/indexer/search", params={"q": "x", "indexer": "nope"}).status_code == 400
    by_url = client.get("/api/indexer/search", params={"q": "https://fallback.example/title/fb1"}).json()
    assert by_url[0]["indexer_id"] == "fb1"

    sid = client.post("/api/series", json={"indexer_id": "fb1", "indexer": "demofb", "monitor": "none"}).json()["id"]
    d = client.get(f"/api/series/{sid}").json()
    assert (d["indexer"], d["indexer_name"]) == ("demofb", "Fallback Index")
    res = client.get("/api/indexer/search", params={"q": "tower", "indexer": "demofb"}).json()
    assert res[0]["library_id"] == sid

    other = library.add_series("1", monitor=MonitorMode.NONE)
    d = client.put(f"/api/series/{other}/indexer", json={"url": "https://fallback.example/title/fb1"})
    assert d.status_code == 409  # already in the library
    client.delete(f"/api/series/{sid}")
    d = client.put(f"/api/series/{other}/indexer", json={"url": "https://fallback.example/title/fb1"}).json()
    assert (d["indexer"], d["indexer_id"], d["index_state"]) == ("demofb", "fb1", "linked")


def test_settings_accept_known_fallback_indexers_only(client):
    assert client.put("/api/settings", json={"fallback_indexers": ["nope"]}).status_code == 400
    assert client.put("/api/settings", json={"fallback_indexers": []}).json()["fallback_indexers"] == []


def test_mangadex_identifies_itself_instead_of_posing_as_a_browser():
    from manhuascraper import __version__
    md = MangaDex()
    try:
        assert md.http.session.headers["User-Agent"] == f"ManhuaScraper/{__version__}"
    finally:
        md.close()


def test_mangadex_covers_load_through_the_app(client, library, monkeypatch):
    from conftest import FakeResponse as FR
    url = f"https://uploads.mangadex.org/covers/{DCC}/x.jpg"
    md = library.indexer_for("mangadex")

    class Http:
        def request(self, method, u, **kw):
            assert u == url
            r = FR(b"jpegdata")
            r.headers = {"content-type": "image/jpeg"}
            return r

        def close(self):
            pass

    monkeypatch.setattr(md, "http", Http())
    monkeypatch.setattr(md, "search", lambda q: [md.parse_summary({"id": DCC, "attributes": {"title": {"en": "X"}},
        "relationships": [{"type": "cover_art", "attributes": {"fileName": "x.jpg"}}]})])
    res = client.get("/api/indexer/search", params={"q": "x", "indexer": "mangadex"}).json()
    assert res[0]["cover_url"].startswith("/api/indexer/image?indexer=mangadex&url=")
    img = client.get(res[0]["cover_url"])
    assert img.status_code == 200 and img.content == b"jpegdata" and img.headers["content-type"] == "image/jpeg"
    bad = client.get("/api/indexer/image", params={"indexer": "mangadex", "url": "https://evil.example/x.jpg"})
    assert bad.status_code == 400
