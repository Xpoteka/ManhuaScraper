"""MangaDex as a download site, against trimmed real API answers (captured 2026-12-05)."""

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from manhuascraper import __version__
from manhuascraper.sources import available
from manhuascraper.sources.base import ChapterInfo, SeriesStatus, SourceError
from manhuascraper.sources.http import HttpError
from manhuascraper.sources.mangadex import MangaDex

FIX = Path(__file__).parent / "fixtures"
MID = "b1461071-bfbb-43e7-a5b6-a7ba5904649f"


def load(name):
    return json.loads((FIX / name).read_text())


class FakeResponse:
    def __init__(self, body):
        self._body = body
        self.status_code = 200

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeSession:
    def __init__(self):
        self.headers = {}


class FakeHttp:
    """Answers by path from a {path: body | [bodies, one per call]} map; records params."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.session = FakeSession()

    def get(self, url, params=None, **kw):
        path = url.replace("https://api.mangadex.org", "")
        self.calls.append((path, list(params or [])))
        body = self.routes[path]
        if isinstance(body, list):
            body = body.pop(0)
        if isinstance(body, HttpError):
            raise body
        return FakeResponse(copy.deepcopy(body))

    def request(self, method, url, params=None, **kw):
        return self.get(url, params=params, **kw)

    def close(self):
        pass


def make(**extra):
    r = {
        "/manga": load("mangadex_source_search.json"),
        f"/manga/{MID}": load("mangadex_source_manga.json"),
        f"/manga/{MID}/feed": load("mangadex_feed.json"),
    }
    r.update(extra)
    http = FakeHttp(r)
    return MangaDex(http=http), http


def feed_item(cid, chapter, created, **attrs):
    a = {"chapter": chapter, "title": "", "translatedLanguage": "en", "externalUrl": None,
         "isUnavailable": False, "pages": 10, "createdAt": created, "publishAt": created, "readableAt": created}
    a.update(attrs)
    return {"id": cid, "type": "chapter", "attributes": a, "relationships": []}


def test_registered_and_identifies_itself():
    assert available()["mangadex"] is MangaDex
    src, http = make()
    assert http.session.headers["User-Agent"] == f"ManhuaScraper/{__version__}"


def test_image_client_identifies_itself_too():
    src = MangaDex()
    try:
        client = src.image_http
        assert client is not src.http
        assert client.session.headers["User-Agent"].startswith("ManhuaScraper/")
        assert src.image_http is client
    finally:
        src.close()


def test_search():
    src, http = make()
    results = src.search("martial peak", page=2)
    path, params = http.calls[0]
    assert path == "/manga"
    assert ("title", "martial peak") in params and ("offset", "20") in params
    assert ("availableTranslatedLanguage[]", "en") in params
    assert results[0].source == "mangadex"
    assert results[0].series_id == MID
    assert results[0].url == f"https://mangadex.org/title/{MID}"
    assert results[0].cover_url.startswith(f"https://uploads.mangadex.org/covers/{MID}/")


def test_browse_without_query_lists_most_followed():
    src, http = make()
    src.search("")
    params = http.calls[0][1]
    assert ("order[followedCount]", "desc") in params
    assert not any(k == "title" for k, _ in params)


def test_get_series():
    src, http = make()
    d = src.get_series(MID)
    assert [c[0] for c in http.calls] == [f"/manga/{MID}", f"/manga/{MID}/feed"]
    feed_params = http.calls[1][1]
    for p in [("translatedLanguage[]", "en"), ("includeExternalUrl", "0"), ("includeUnavailable", "0"),
              ("includeFuturePublishAt", "0"), ("limit", "500"), ("offset", "0")]:
        assert p in feed_params
    assert d.source == "mangadex" and d.series_id == MID
    assert d.title and d.url == f"https://mangadex.org/title/{MID}"
    assert d.status == SeriesStatus.ONGOING
    assert d.authors and d.genres
    assert [c.number for c in d.chapters] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    first = d.chapters[0]
    assert first.url == f"https://mangadex.org/chapter/{first.chapter_id}"
    assert first.published_at == datetime(2018, 5, 1, 9, 49, 26, tzinfo=timezone.utc)


def test_get_series_pages_through_feed():
    page1 = {"result": "ok", "data": [feed_item(f"00000000-0000-0000-0000-{i:012d}", str(i), "2020-01-01T00:00:00+00:00")
                                      for i in range(1, 501)], "total": 501}
    page2 = {"result": "ok", "data": [feed_item("00000000-0000-0000-0000-999999999999", "501",
                                                "2020-01-02T00:00:00+00:00")], "total": 501}
    src, http = make(**{f"/manga/{MID}/feed": [page1, page2]})
    d = src.get_series(MID)
    assert len(d.chapters) == 501
    offsets = [dict(p)["offset"] for path, p in http.calls if path.endswith("/feed")]
    assert offsets == ["0", "500"]


def test_bad_series_id_and_missing_series():
    src, http = make()
    with pytest.raises(SourceError, match="Not a MangaDex"):
        src.get_series("solo-leveling")
    assert http.calls == []
    src, _ = make(**{f"/manga/{MID}": {"result": "error", "errors": [{"detail": "Manga could not be found"}]}})
    with pytest.raises(SourceError, match="not found on MangaDex"):
        src.get_series(MID)
    src, _ = make(**{f"/manga/{MID}": HttpError(404, "x")})
    with pytest.raises(SourceError, match="not found on MangaDex"):
        src.get_series(MID)


def test_not_json_is_a_source_error():
    src, _ = make(**{"/manga": ValueError("bad")})
    with pytest.raises(SourceError, match="not JSON"):
        src.search("x")


def test_chapter_filtering_and_duplicates():
    src = MangaDex(http=FakeHttp({}))
    items = [
        feed_item("c2-late-uuid", "2", "2021-02-01T00:00:00+00:00"),
        feed_item("c2-first-uuid", "2", "2021-01-01T00:00:00+00:00", title="Second"),
        feed_item("c3-external", "3", "2021-01-01T00:00:00+00:00", externalUrl="https://mangaplus.example/3"),
        feed_item("c4-gone", "4", "2021-01-01T00:00:00+00:00", isUnavailable=True),
        feed_item("c5-empty", "5", "2021-01-01T00:00:00+00:00", pages=0),
        feed_item("c6-es", "6", "2021-01-01T00:00:00+00:00", translatedLanguage="es"),
        feed_item("c7", "7.5", "2021-01-01T00:00:00+00:00"),
        feed_item("oneshot", None, "2021-01-01T00:00:00+00:00"),
    ]
    chapters = src.parse_chapters(MID, items)
    assert [(c.number, c.chapter_id, c.title) for c in chapters] == [
        (2.0, "c2-first-uuid", "Second"), (7.5, "c7", None)]


def test_oneshot_becomes_chapter_one():
    src = MangaDex(http=FakeHttp({}))
    chapters = src.parse_chapters(MID, [feed_item("os", None, "2021-01-01T00:00:00+00:00", title="Oneshot")])
    assert [(c.number, c.chapter_id) for c in chapters] == [(1.0, "os")]


def test_get_pages():
    athome = load("mangadex_athome.json")
    cid = "f5cb46fa-eceb-40ae-a5ea-a5c28f47c2a0"
    src, http = make(**{f"/at-home/server/{cid}": athome})
    ch = ChapterInfo("mangadex", MID, cid, 1.0, url=f"https://mangadex.org/chapter/{cid}")
    pages = src.get_pages(ch)
    base = athome["baseUrl"]
    digest = athome["chapter"]["hash"]
    assert [p.url for p in pages] == [f"{base}/data/{digest}/{f}" for f in athome["chapter"]["data"]]
    assert [p.index for p in pages] == [0, 1, 2]


def test_get_pages_uses_the_pasted_chapter_link():
    athome = load("mangadex_athome.json")
    picked = "11111111-2222-3333-4444-555555555555"
    src, http = make(**{f"/at-home/server/{picked}": athome})
    ch = ChapterInfo("mangadex", MID, "f5cb46fa-eceb-40ae-a5ea-a5c28f47c2a0", 1.0,
                     url=f"https://mangadex.org/chapter/{picked}/1")
    src.get_pages(ch)
    assert http.calls[0][0] == f"/at-home/server/{picked}"


def test_get_pages_errors():
    src, _ = make()
    with pytest.raises(SourceError, match="Not a MangaDex chapter"):
        src.get_pages(ChapterInfo("mangadex", MID, "nope", 1.0))
    cid = "f5cb46fa-eceb-40ae-a5ea-a5c28f47c2a0"
    src, _ = make(**{f"/at-home/server/{cid}": {"result": "ok", "baseUrl": "", "chapter": {}}})
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("mangadex", MID, cid, 1.0))


def test_links():
    cid = "f5cb46fa-eceb-40ae-a5ea-a5c28f47c2a0"
    chapter = {"result": "ok", "data": {"id": cid, "attributes": {"chapter": "12.5"},
                                        "relationships": [{"id": MID, "type": "manga"}]}}
    src, _ = make(**{f"/chapter/{cid}": chapter})
    assert src.series_id_from_url(f"https://mangadex.org/title/{MID}/wu-lian-dian-feng") == MID
    assert src.series_id_from_url("https://comizy.io/solo-leveling") is None
    assert src.chapter_from_url(f"https://mangadex.org/chapter/{cid}/3") == (MID, 12.5)
    assert src.chapter_from_url(f"https://mangadex.org/title/{MID}") is None
    assert src.chapter_from_url("https://example.com/chapter/1") is None
    assert src.chapter_from_url("https://mangadex.org/chapter/not-a-uuid") is None


def test_chapter_link_lookup_failure_is_none():
    cid = "f5cb46fa-eceb-40ae-a5ea-a5c28f47c2a0"
    src, _ = make(**{f"/chapter/{cid}": {"result": "error", "errors": []}})
    assert src.chapter_from_url(f"https://mangadex.org/chapter/{cid}") is None
