"""The 18+ download sites, against trimmed real pages and JSON (captured 2026-12-05).

Manga18fx and Manhwa18.cc (same site software), Hentai20, Hentara and Manhwa18.com.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from manhuascraper.sources import available
from manhuascraper.sources.base import ChapterInfo, SeriesStatus, SourceError
from manhuascraper.sources.common import chapter_number, chapter_title, is_raw, parse_date
from manhuascraper.sources.hentai20 import Hentai20
from manhuascraper.sources.hentara import Hentara
from manhuascraper.sources.http import HttpError
from manhuascraper.sources.manga18 import Manga18fx, Manhwa18cc
from manhuascraper.sources.manhwa18com import Manhwa18com

FIX = Path(__file__).parent / "fixtures"


def text(name):
    return (FIX / name).read_text()


class FakeResponse:
    def __init__(self, body):
        self._body = body
        self.status_code = 200

    @property
    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    def json(self):
        return json.loads(self._body) if isinstance(self._body, str) else self._body


class FakeHttp:
    """Answers from a {url: body | exception} map (query strings ignored) and records the calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.headers = []

    def get(self, url, params=None, headers=None, **kw):
        self.calls.append((url, params or {}))
        self.headers.append(headers or {})
        if url not in self.routes:
            raise AssertionError(f"unexpected url {url}")
        body = self.routes[url]
        if isinstance(body, Exception):
            raise body
        return FakeResponse(body)

    def close(self):
        pass


def test_all_registered_as_adult_sites():
    sites = available()
    for key, cls in [("manga18fx", Manga18fx), ("manhwa18cc", Manhwa18cc), ("hentai20", Hentai20),
                     ("hentara", Hentara), ("manhwa18com", Manhwa18com)]:
        assert sites[key] is cls and cls.adult
    assert not sites["mangahub"].adult and not sites["comizy"].adult


# ------------------------------------------------------------------ shared helpers

@pytest.mark.parametrize("value,number", [
    ("Chapter 12", 12), ("Chapter 324.5", 324.5), ("chap 04", 4), ("Ch. 7 - The Return", 7), ("Episode 3", 3),
    ("Chapter 12,5", 12.5), ("Notice", None),
])
def test_chapter_number(value, number):
    assert chapter_number(value) == number


def test_chapter_number_from_slug_and_title():
    assert chapter_number(None, "chapter-324-5") == 324.5
    assert chapter_number(None, "secret-class-chapter-12") == 12
    assert chapter_number("", "nothing") is None
    assert chapter_title("Chapter 12 - The Return") == "The Return"
    assert chapter_title("Chapter 12") is None


def test_parse_date():
    now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    assert parse_date("26 Nov 26") == datetime(2026, 11, 26, tzinfo=timezone.utc)
    assert parse_date("November 26, 2026") == datetime(2026, 11, 26, tzinfo=timezone.utc)
    assert parse_date("26/11/2026") == datetime(2026, 11, 26, tzinfo=timezone.utc)
    assert parse_date("2026-07-30T14:55:16.698Z").date().isoformat() == "2026-07-30"
    assert parse_date("3 hours ago", now) == now - timedelta(hours=3)
    assert parse_date("an hour ago", now) == now - timedelta(hours=1)
    assert parse_date("yesterday", now) == now - timedelta(days=1)
    assert parse_date("whenever") is None and parse_date(None) is None


def test_is_raw():
    assert is_raw("Secret Class Raw") and is_raw("x", "secret-class-raw-01")
    assert not is_raw("Drawing Room", "drawing-room")


# ------------------------------------------------------------------ Manga18fx / Manhwa18.cc

def m18fx(**extra):
    http = FakeHttp({
        "https://manga18fx.com/search": text("manga18fx_search.html"),
        "https://manga18fx.com/hot-manga": text("manga18fx_search.html"),
        "https://manga18fx.com/manga/secret-class-01": text("manga18fx_series.html"),
        "https://manga18fx.com/manga/secret-class-01/chapter-325": text("manga18fx_chapter.html"),
        **extra,
    })
    return Manga18fx(http=http), http


def test_manga18fx_search_leaves_out_raws():
    src, http = m18fx()
    res = src.search("secret class")
    assert [(r.series_id, r.title) for r in res] == [("secret-class-01", "Secret Class")]
    assert res[0].url == "https://manga18fx.com/manga/secret-class-01"
    assert res[0].cover_url.startswith("https://manga18fx.com/")
    assert http.calls[0] == ("https://manga18fx.com/search", {"q": "secret class"})
    src.search("", page=2)
    assert http.calls[-1] == ("https://manga18fx.com/hot-manga", {"page": 2})


def test_manga18fx_series():
    src, _ = m18fx()
    d = src.get_series("secret-class-01")
    assert d.title == "Secret Class" and d.status == SeriesStatus.ONGOING
    assert "Adult" in d.genres and d.authors == ["Wang Kang Cheol"] and d.artists == ["Minachan"]
    assert "비밀 수업" in d.alt_titles and d.description.startswith("DAE-HO")
    assert d.cover_url.endswith(".jpg")
    first, last = d.chapters[0], d.chapters[-1]
    assert (first.number, first.chapter_id) == (1, "chapter-1")
    assert (last.number, last.chapter_id, last.published_at.date().isoformat()) == (325, "chapter-325", "2026-11-26")
    assert 324.5 in [c.number for c in d.chapters]
    assert last.url == "https://manga18fx.com/manga/secret-class-01/chapter-325"


def test_manga18fx_pages_and_links():
    src, _ = m18fx()
    ch = ChapterInfo("manga18fx", "secret-class-01", "chapter-325", 325)
    pages = src.get_pages(ch)
    assert len(pages) == 39 and pages[0].url.startswith("https://img01.manga18fx.com/")
    assert pages[0].headers == {"Referer": "https://manga18fx.com/"}
    assert src.series_id_from_url("https://manga18fx.com/manga/secret-class-01") == "secret-class-01"
    assert src.chapter_from_url("https://manga18fx.com/manga/secret-class-01/chapter-324-5") == ("secret-class-01", 324.5)
    assert src.series_id_from_url("https://manga18fx.com/manga-genre/adult") is None
    assert src.series_id_from_url("https://manhwa18.cc/webtoon/secret-class-01") is None


def test_manga18fx_missing_series_and_chapter():
    src, _ = m18fx(**{"https://manga18fx.com/manga/nope": HttpError(404, "x"),
                      "https://manga18fx.com/manga/blank": "<html><body>Nothing</body></html>",
                      "https://manga18fx.com/manga/secret-class-01/chapter-1": "<html></html>",
                      "https://manga18fx.com/manga/secret-class-01/chapter-2": HttpError(404, "x")})
    for sid in ("nope", "blank"):
        with pytest.raises(SourceError, match="not found"):
            src.get_series(sid)
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("manga18fx", "secret-class-01", "chapter-1", 1))
    with pytest.raises(SourceError, match="gone"):
        src.get_pages(ChapterInfo("manga18fx", "secret-class-01", "chapter-2", 2))


def test_manhwa18cc_is_the_same_software_with_its_own_paths():
    http = FakeHttp({"https://manhwa18.cc/search": text("manhwa18cc_search.html"),
                     "https://manhwa18.cc/webtoon/secret-class-01": text("manhwa18cc_series.html")})
    src = Manhwa18cc(http=http)
    assert [r.series_id for r in src.search("secret class")] == ["secret-class-01"]
    d = src.get_series("secret-class-01")
    assert d.title == "Secret Class"  # the "18+" badge in the heading is not part of the title
    assert d.adult  # that badge marks it 18+ even without an Adult genre
    assert d.chapters[-1].url == "https://manhwa18.cc/webtoon/secret-class-01/chapter-325"
    assert src.series_id_from_url("https://manhwa18.cc/webtoon/secret-class-01/chapter-3") == "secret-class-01"


# ------------------------------------------------------------------ Hentai20

def h20(**extra):
    http = FakeHttp({
        "https://hentai20.io/": text("hentai20_search.html"),
        "https://hentai20.io/page/2/": text("hentai20_search.html"),
        "https://hentai20.io/manga/": text("hentai20_search.html"),
        "https://hentai20.io/manga/secret-class/": text("hentai20_series.html"),
        "https://hentai20.io/secret-class-chapter-325/": text("hentai20_chapter.html"),
        **extra,
    })
    return Hentai20(http=http), http


def test_hentai20_search_reads_only_the_results():
    src, http = h20()
    res = src.search("secret class")
    assert res[0].series_id == "secret-class" and res[0].title == "Secret Class"
    assert res[0].cover_url == "https://hentai20.io/wp-content/uploads/2024/08/secret-class-01.jpg"  # full size
    assert all("raw" not in r.series_id for r in res)
    assert http.calls[0] == ("https://hentai20.io/", {"s": "secret class"})
    src.search("secret class", page=2)
    assert http.calls[-1] == ("https://hentai20.io/page/2/", {"s": "secret class"})
    src.search("")
    assert http.calls[-1] == ("https://hentai20.io/manga/", {"order": "popular"})


def test_hentai20_series_and_pages():
    src, _ = h20()
    d = src.get_series("secret-class")
    assert d.title == "Secret Class" and d.adult and d.status == SeriesStatus.ONGOING
    assert d.description.startswith("Dae Ho")
    last = d.chapters[-1]
    assert (last.number, last.chapter_id, last.published_at.date().isoformat()) == (
        325, "secret-class-chapter-325", "2026-11-26")
    assert 324.5 in [c.number for c in d.chapters]
    pages = src.get_pages(last)
    assert len(pages) == 39 and pages[0].url.startswith("https://img.hentai1.io/")


def test_hentai20_links_and_errors():
    src, _ = h20(**{"https://hentai20.io/manga/nope/": HttpError(404, "x"),
                    "https://hentai20.io/x-chapter-1/": "<html><body><div id='readerarea'></div></body></html>"})
    assert src.series_id_from_url("https://hentai20.io/manga/secret-class/") == "secret-class"
    assert src.chapter_from_url("https://hentai20.io/secret-class-chapter-324-5/") == ("secret-class", 324.5)
    assert src.series_id_from_url("https://hentai20.io/genres/x/") is None
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("hentai20", "x", "x-chapter-1", 1))


def test_hentai20_pages_without_the_reader_script():
    html = '<div id="readerarea"><img src="https://img.hentai1.io/a/1.jpg"><img src=" https://img.hentai1.io/a/2.jpg"></div>'
    assert [p.url for p in Hentai20.parse_pages(html)] == ["https://img.hentai1.io/a/1.jpg", "https://img.hentai1.io/a/2.jpg"]


# ------------------------------------------------------------------ Hentara

def hentara(**extra):
    http = FakeHttp({
        "https://cdn.hentara.com/data/index.json": text("hentara_index.json"),
        "https://cdn.hentara.com/data/comics/secret-class.json": text("hentara_comic.json"),
        "https://cdn.hentara.com/data/episodes/secret-class/308.json": text("hentara_episode.json"),
        **extra,
    })
    return Hentara(http=http), http


def test_hentara_searches_its_series_list_once():
    src, http = hentara()
    res = src.search("Secret Class")
    assert [r.series_id for r in res][:2] == ["secret-class", "secret-class-01"]  # exact title first
    assert res[0].url == "https://hentara.com/manhwa/secret-class"
    assert res[0].cover_url == "https://cdn.hentara.com/secret-class/thumbnail.png"
    assert src.search("lesson secret")[0].series_id == "a-secret-lesson-with-my-younger-sister"
    assert src.search("zzz") == []
    assert src.search("")[0].series_id == "teach-me-first"  # most read first
    assert src.search("", page=2) == []
    assert len(http.calls) == 1  # the list is kept for a while


def test_hentara_series_and_pages():
    src, _ = hentara()
    d = src.get_series("secret-class")
    assert d.title == "Secret Class" and d.adult and d.url == "https://hentara.com/manhwa/secret-class"
    assert [c.number for c in d.chapters][:3] == [1, 2, 3]
    last = d.chapters[-1]
    assert (last.chapter_id, last.number, last.url) == ("308", 308, "https://hentara.com/manhwa/secret-class/chapter-308")
    assert last.published_at.date().isoformat() == "2026-07-30"
    pages = src.get_pages(last)
    assert len(pages) == 22 and pages[0].url == "https://cdn.hentara.com/secret-class/chapter-308/001.jpg"
    assert pages[0].headers == {"Referer": "https://hentara.com/"}


def test_hentara_errors_and_links():
    src, _ = hentara(**{"https://cdn.hentara.com/data/comics/nope.json": HttpError(404, "x"),
                        "https://cdn.hentara.com/data/comics/empty.json": {"comic": None},
                        "https://cdn.hentara.com/data/episodes/secret-class/1.json": {"pages": []}})
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")
    with pytest.raises(SourceError, match="not found"):
        src.get_series("empty")
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("hentara", "secret-class", "1", 1))
    assert src.series_id_from_url("https://hentara.com/manhwa/secret-class/chapter-12") == "secret-class"
    assert src.series_id_from_url("https://manhwaepisodes.com/manhwa/queen-bee") == "queen-bee"
    assert src.chapter_from_url("https://hentara.com/manhwa/secret-class/chapter-12") == ("secret-class", 12)
    assert src.series_id_from_url("https://hentara.com/genres/adult") is None


def test_hentara_bad_series_list():
    src, _ = hentara(**{"https://cdn.hentara.com/data/index.json": {"oops": True}})
    with pytest.raises(SourceError, match="series list"):
        src.search("x")


def test_hentara_uncensored_title_gets_a_plain_alt_title():
    d = Hentara.parse_series(Hentara(http=FakeHttp({})), "x", {"comic": {"title": "Queen Bee (Uncensored)"},
                                                              "episodes": [{"episode_number": "x"}]})
    assert d.alt_titles == ["Queen Bee"] and d.chapters == []


# ------------------------------------------------------------------ Manhwa18.com

def m18com(**extra):
    http = FakeHttp({
        "https://manhwa18.com/tim-kiem": text("manhwa18com_search.html"),
        "https://manhwa18.com/manga/secret-class": text("manhwa18com_series.html"),
        "https://manhwa18.com/manga/secret-class/chapter-325-net-99846": text("manhwa18com_chapter.html"),
        **extra,
    })
    return Manhwa18com(http=http), http


def test_manhwa18com_search():
    src, http = m18com()
    res = src.search("secret class", page=2)
    assert [r.series_id for r in res] == ["secret-class", "secret-class-uncensored-fan-edition"]
    assert res[0].cover_url.startswith("https://manhwa18.com/storage/")
    assert http.calls[0] == ("https://manhwa18.com/tim-kiem", {"q": "secret class", "page": 2})


def test_manhwa18com_series_numbers_come_from_the_link_title():
    src, _ = m18com()
    d = src.get_series("secret-class")
    assert d.title == "Secret class" and d.adult and d.status == SeriesStatus.ONGOING
    assert d.authors == ["Wang Kang Cheol"] and "Adult" in d.genres and "Manhwa" not in d.genres
    assert d.alt_titles == ["Secret class manhwa"] and d.cover_url.startswith("https://manhwa18.com/storage/")
    by_id = {c.chapter_id: c for c in d.chapters}
    assert by_id["chapter-3245-net-99597"].number == 324.5  # not 3245
    assert by_id["chap-01-361-net-33448"].number == 1
    assert by_id["chapter-325-net-99846"].published_at.date().isoformat() == "2026-11-26"
    pages = src.get_pages(by_id["chapter-325-net-99846"])
    assert len(pages) == 9 and pages[0].url.startswith("https://min.manhwa18.net/")


def test_manhwa18com_links_and_errors():
    src, _ = m18com(**{"https://manhwa18.com/manga/nope": HttpError(404, "x"),
                       "https://manhwa18.com/manga/secret-class/x": "<html></html>"})
    assert src.series_id_from_url("https://manhwa18.com/manga/secret-class/chapter-3") == "secret-class"
    assert src.chapter_from_url("https://manhwa18.com/manga/secret-class/chapter-3245-net-99597") is None
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("manhwa18com", "secret-class", "x", 1))
    assert Manhwa18com.download_pages < Manga18fx.download_pages  # big pages: gentler defaults
