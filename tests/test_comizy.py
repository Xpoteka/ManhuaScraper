"""Comizy source, against trimmed real pages and API answers (captured 2026-12-05)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from manhuascraper.sources import available
from manhuascraper.sources.base import ChapterInfo, SeriesStatus, SourceError
from manhuascraper.sources.comizy import Comizy, chapter_number, next_data
from manhuascraper.sources.http import HttpError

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
    """Answers from a {url-prefix: body | exception} map and records the calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.headers = []

    def get(self, url, params=None, headers=None, **kw):
        full = url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
        self.calls.append(full)
        self.headers.append(headers or {})
        for key in sorted(self.routes, key=len, reverse=True):
            if full == key or full.startswith(key + "?"):
                body = self.routes[key]
                if isinstance(body, Exception):
                    raise body
                return FakeResponse(body)
        raise AssertionError(f"unexpected url {full}")

    def close(self):
        pass


SERIES = "https://comizy.io/solo-leveling"
API = "https://api.comizy.io/titles/4N90moOv/chapters"


def routes(**extra):
    r = {
        "https://comizy.io/search": text("comizy_search.html"),
        SERIES: text("comizy_series.html"),
        API: text("comizy_chapters.json"),
        "https://comizy.io/solo-leveling/chapter-202": text("comizy_chapter.html"),
    }
    r.update(extra)
    return r


def make(**extra):
    http = FakeHttp(routes(**extra))
    return Comizy(http=http), http


def test_registered():
    assert available()["comizy"] is Comizy
    assert Comizy.key == "comizy" and Comizy.name == "Comizy"


@pytest.mark.parametrize("name,slug,expected", [
    ("Chapter 202", "chapter-202", 202.0),
    ("Chapter 0.1", "chapter-0-1", 0.1),
    ("Chapter 0: Prologue", "chapter-0-prologue", 0.0),
    ("Chapter 12,5", "", 12.5),
    ("Ch. 7 - The end", "", 7.0),
    ("Episode 3", "", 3.0),
    ("Something", "chapter-15-2", 15.2),
    ("Chapter : Notice (official translation)", "chapter-notice-official-translation", None),
    ("Chapter side-story-1", "chapter-side-story-1", None),
    ("Notice.", "notice", None),
    ("Hitaus.156", "hitaus-156", None),
    ("Vol.2 Chapter 132", "vol-2-chapter-132", 132.0),
    ("Vol.2 Chapter 129.1", "vol-2-chapter-129-1", 129.1),
    ("Volume 3 - Chapter 4: Home", "", 4.0),
    ("Something", "vol-2-chapter-15-2", 15.2),
    (None, None, None),
])
def test_chapter_number(name, slug, expected):
    assert chapter_number(name, slug) == expected


@pytest.mark.parametrize("raw,expected", [
    ("Jang Sung-Rak (장성락)", "Jang Sung-Rak"),
    ("추공 (Chugong)", "Chugong"),
    ("Redice", "Redice"),
    ("장성락 (장성락)", "장성락"),
])
def test_person(raw, expected):
    from manhuascraper.sources.comizy import _person
    assert _person(raw) == expected


def test_next_data_errors():
    with pytest.raises(SourceError):
        next_data("<html>Just a moment...</html>")
    with pytest.raises(SourceError):
        next_data('<script id="__NEXT_DATA__" type="application/json">{"nope": 1}</script>')


def test_search_skips_raw_uploads():
    src, http = make()
    results = src.search("solo leveling")
    assert http.calls == ["https://comizy.io/search?q=solo leveling"]
    assert [r.series_id for r in results] == ["solo-leveling", "solo-leveling-ragnarok"]
    first = results[0]
    assert first.source == "comizy"
    assert first.title == "Solo Leveling"
    assert first.url == "https://comizy.io/solo-leveling"
    assert first.cover_url.startswith("https://rx.comizy.io/covers/")


def test_search_pages_and_browse():
    src, http = make()
    src.search("", page=1)
    src.search("solo", page=3)
    assert http.calls == ["https://comizy.io/search", "https://comizy.io/search?q=solo&page=3"]


def test_get_series_uses_api_for_full_list():
    src, http = make()
    d = src.get_series("solo-leveling")
    assert http.calls == [SERIES, API]
    assert http.headers[1]["Origin"] == "https://comizy.io"
    assert d.title == "Solo Leveling"
    assert d.url == SERIES
    assert d.status == SeriesStatus.COMPLETED
    assert d.cover_url.startswith("https://rx.comizy.io/covers/")
    assert "Na Honjaman Level-Up" in d.alt_titles and "Solo Leveling" not in d.alt_titles
    assert "Chugong" in d.authors  # "추공 (Chugong)": the Latin name is kept
    assert "Jang Sung-Rak" in d.artists  # "(장성락)" removed
    assert "Action" in d.genres and "Manhwa" in d.genres
    assert d.description and d.description.startswith("10 years ago")

    numbers = [c.number for c in d.chapters]
    # Notices, announcements and side stories without a number are left out.
    assert numbers == [0.0, 0.1, 1.0, 201.0, 202.0]
    last = d.chapters[-1]
    assert last.chapter_id == "chapter-202"
    assert last.url == "https://comizy.io/solo-leveling/chapter-202"
    assert last.title is None
    assert last.published_at == datetime(2025, 1, 10, 14, 29, 4, tzinfo=timezone.utc)
    assert d.chapters[0].title == "Prologue"
    assert not any(c.locked for c in d.chapters)


def test_get_series_falls_back_to_page_chapters_when_api_list_is_empty():
    src, _ = make(**{API: {"success": True, "data": {"chapters": []}}})
    d = src.get_series("solo-leveling")
    assert [c.number for c in d.chapters][-1] == 202.0  # from the page's newest 50


def test_get_series_api_failure_is_a_source_error():
    src, _ = make(**{API: {"success": False, "message": "Rate limited"}})
    with pytest.raises(SourceError, match="Rate limited"):
        src.get_series("solo-leveling")


def test_get_series_not_found():
    src, _ = make(**{"https://comizy.io/nope": HttpError(404, "https://comizy.io/nope")})
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")
    src, _ = make(**{"https://comizy.io/gone": text("comizy_search.html")})
    with pytest.raises(SourceError, match="not found"):
        src.get_series("gone")
    src, _ = make(**{"https://comizy.io/down": HttpError(500, "https://comizy.io/down")})
    with pytest.raises(HttpError):
        src.get_series("down")


def test_duplicate_numbers_keep_first_upload():
    src = Comizy(http=FakeHttp({}))
    items = [
        {"id": "b", "name": "Chapter 5", "slug": "chapter-5-v2", "updated_at": "2025-02-01T00:00:00Z", "number": 9},
        {"id": "a", "name": "Chapter 5", "slug": "chapter-5", "updated_at": "2025-01-01T00:00:00Z", "number": 8},
        {"id": "c", "name": "Chapter 6", "slug": "", "number": 10},  # no slug: unusable
        {"id": "d", "name": "Chapter 7", "slug": "chapter-7", "updatedAt": None, "number": 11},
    ]
    chapters = src.parse_chapters("x", items)
    assert [(c.number, c.chapter_id) for c in chapters] == [(5.0, "chapter-5"), (7.0, "chapter-7")]
    assert chapters[1].published_at is None


def test_volume_chapters_count_but_never_replace_a_plain_one():
    src = Comizy(http=FakeHttp({}))
    items = [
        {"name": "Vol.2 Chapter 5", "slug": "vol-2-chapter-5", "updated_at": "2024-01-01T00:00:00Z"},
        {"name": "Chapter 5", "slug": "chapter-5", "updated_at": "2025-01-01T00:00:00Z"},
        {"name": "Vol.2 Chapter 6 : The Gate", "slug": "vol-2-chapter-6", "updated_at": "2024-01-02T00:00:00Z"},
    ]
    chapters = src.parse_chapters("x", items)
    assert [(c.number, c.chapter_id, c.title) for c in chapters] == [
        (5.0, "chapter-5", None), (6.0, "vol-2-chapter-6", "The Gate")]
    assert src.chapter_from_url("https://comizy.io/x/vol-2-chapter-6") == ("x", 6.0)


def test_get_pages():
    src, http = make()
    ch = ChapterInfo("comizy", "solo-leveling", "chapter-202", 202.0)
    pages = src.get_pages(ch)
    assert http.calls == ["https://comizy.io/solo-leveling/chapter-202"]
    assert [p.index for p in pages] == [0, 1, 2]
    assert all(p.url.startswith("https://x") and ".cmzcdn.org/" in p.url for p in pages)
    # The image CDN turns away a browser-like request that does not say it is for an image.
    assert pages[0].headers == {"Referer": "https://comizy.io/", "Sec-Fetch-Dest": "image",
                                "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Site": "cross-site"}


def test_get_pages_from_page_list_when_images_missing():
    props = {"initialChapter": {"images": [], "pages": [{"url": "https://x1.cmzcdn.org/e/a.webp"}, {"nope": 1}]}}
    pages = Comizy.parse_pages(props)
    assert [p.url for p in pages] == ["https://x1.cmzcdn.org/e/a.webp"]


def test_get_pages_errors():
    empty = text("comizy_chapter.html").replace('"images": [', '"images_": [').replace('"pages": [', '"pages_": [')
    src, _ = make(**{"https://comizy.io/solo-leveling/chapter-202": empty})
    ch = ChapterInfo("comizy", "solo-leveling", "chapter-202", 202.0)
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ch)
    src, _ = make(**{"https://comizy.io/solo-leveling/chapter-202": HttpError(404, "x")})
    with pytest.raises(SourceError, match="gone"):
        src.get_pages(ch)
    src, _ = make(**{"https://comizy.io/solo-leveling/chapter-202": HttpError(502, "x")})
    with pytest.raises(HttpError):
        src.get_pages(ch)


@pytest.mark.parametrize("url,expected", [
    ("https://comizy.io/solo-leveling", "solo-leveling"),
    ("https://www.comizy.io/solo-leveling/chapter-3?x=1", "solo-leveling"),
    ("https://mangabuddy.com/solo-leveling", "solo-leveling"),
    ("https://comizy.io/search?q=solo", None),
    ("https://comizy.io/genres/action", None),
    ("https://comizy.io/", None),
    ("https://mangahub.io/manga/solo-leveling", None),
])
def test_series_id_from_url(url, expected):
    assert Comizy(http=FakeHttp({})).series_id_from_url(url) == expected


def test_chapter_from_url():
    src = Comizy(http=FakeHttp({}))
    assert src.chapter_from_url("https://comizy.io/solo-leveling/chapter-12-5") == ("solo-leveling", 12.5)
    assert src.chapter_from_url("https://comizy.io/solo-leveling") is None
    assert src.chapter_from_url("https://comizy.io/solo-leveling/notice") is None
    assert src.chapter_from_url("https://example.com/solo-leveling/chapter-1") is None
