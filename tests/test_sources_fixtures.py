"""Parser tests against trimmed real API responses (captured 2026-12-04)."""

import json
from datetime import datetime, timezone
from pathlib import Path

from manhuascraper.sources.asurascans import AsuraScans, is_locked
from manhuascraper.sources.base import SeriesStatus
from manhuascraper.sources.mangahub import MangaHub

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


class FakeResponse:
    def __init__(self, data):
        self._data = data
        self.status_code = 200

    def json(self):
        return self._data


class FakeHttp:
    """Answers requests from a {url-substring: json} map, records calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _match(self, url):
        self.calls.append(url)
        for key in sorted(self.routes, key=len, reverse=True):
            if url.endswith(key):
                return FakeResponse(self.routes[key])
        raise AssertionError(f"unexpected url {url}")

    def get(self, url, **kw):
        return self._match(url)

    def post(self, url, json=None, **kw):
        q = json["query"]
        for key, data in self.routes.items():
            if key in q:
                self.calls.append(key)
                return FakeResponse(data)
        raise AssertionError(f"unexpected query {q}")

    def set_cookie(self, *a):
        pass

    def cookie(self, name):
        return None

    def close(self):
        pass


def test_asura_full_flow():
    fx = load("asura_series.json")
    http = FakeHttp({
        "/series": fx["search"],
        "/series/solo-max-level-newbie": {"series": fx["series"]},
        "/series/solo-max-level-newbie/chapters": {"data": fx["chapters"]},
        "/series/solo-max-level-newbie/chapters/1": {"data": {"is_locked": False, "chapter": {"pages": fx["pages"]}}},
    })
    src = AsuraScans(http=http)

    results = src.search("solo")
    assert [r.series_id for r in results] == ["solo-max-level-newbie", "solo-farming-in-the-tower"]
    assert results[0].url == "https://asurascans.com/comics/solo-max-level-newbie-ce13e3a9"

    d = src.get_series("solo-max-level-newbie")
    assert d.title == "Solo Max-Level Newbie"
    assert d.authors == ["Maslow"] and d.artists == ["Swingbat"]
    assert d.genres == ["Manhwa", "Action", "Adventure", "Tower"]
    assert d.status is SeriesStatus.ONGOING
    assert d.description.startswith("Jinhyuk, a gaming Nutuber")
    assert "<p>" not in d.description
    assert d.cover_url.endswith(".webp")
    assert [c.number_str for c in d.chapters] == ["0", "1", "287", "288"]
    assert d.chapters[1].url == "https://asurascans.com/comics/solo-max-level-newbie-ce13e3a9/chapter/1"

    pages = src.get_pages(d.chapters[1])
    assert len(pages) == 3 and pages[0].url.endswith("001.webp?v=1791880194")
    assert pages[0].headers["Referer"] == "https://asurascans.com/"


def test_asura_early_access_window():
    ch = {"early_access_until": "2026-12-04T12:54:03.404621Z"}
    assert is_locked(ch, now=datetime(2026, 12, 4, 10, tzinfo=timezone.utc))
    assert not is_locked(ch, now=datetime(2026, 12, 4, 13, tzinfo=timezone.utc))
    assert is_locked({"is_premium": True})


def test_mangahub_full_flow():
    http = FakeHttp({
        "manga(": load("mangahub_manga.json"),
        "chapter(": load("mangahub_chapter.json"),
    })
    src = MangaHub(http=http)
    d = src.get_series("martial-peak")
    assert d.title == "Martial Peak"
    assert d.authors == ["Momo (莫默)", "Pikapi (噼咔噼)"]
    assert d.cover_url == "https://thumb.mghcdn.com/rm/martial-peak.jpg"
    assert d.alt_titles == ["Wǔ Liàn Diānfēng", "Martial Peak", "武炼巅峰"]
    assert [c.display_name for c in d.chapters] == ["Chapter 3860", "Chapter 3861", "Chapter 3862"]

    pages = src.get_pages(d.chapters[-1])
    assert [p.url for p in pages] == [
        "https://imgx.mghcdn.com/martial-peak/3862/1.jpg",
        "https://imgx.mghcdn.com/martial-peak/3862/2.jpg",
        "https://imgx.mghcdn.com/martial-peak/3862/3.jpg",
    ]
