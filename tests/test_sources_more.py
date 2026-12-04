"""Source plugin system and edge cases of the built-in sites (no network)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from manhuascraper import sources
from manhuascraper.sources.asurascans import AsuraScans, html_to_text, is_locked
from manhuascraper.sources.base import ChapterInfo, SeriesStatus, SourceError
from manhuascraper.sources.mangahub import MangaHub, parse_page_list

FIX = Path(__file__).parent / "fixtures"


class R:
    def __init__(self, data):
        self._data = data
        self.status_code = 200

    def json(self):
        return self._data


# ------------------------------------------------------------------ base classes


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        ("Ongoing", SeriesStatus.ONGOING),
        (" publishing ", SeriesStatus.ONGOING),
        ("Completed", SeriesStatus.COMPLETED),
        ("ended", SeriesStatus.COMPLETED),
        ("On Hiatus", SeriesStatus.HIATUS),
        ("dropped", SeriesStatus.CANCELLED),
        ("Canceled", SeriesStatus.CANCELLED),
        ("coming soon", SeriesStatus.UNKNOWN),
        (None, SeriesStatus.UNKNOWN),
    ],
)
def test_series_status_parse(raw, status):
    assert SeriesStatus.parse(raw) is status


@pytest.mark.parametrize(
    ("number", "title", "name"),
    [
        (1.0, None, "Chapter 1"),
        (1.5, None, "Chapter 1.5"),
        (12.0, "chapter 12", "Chapter 12"),  # a title that only repeats the number is dropped
        (12.0, "  The End ", "Chapter 12 - The End"),
        (0.0, "", "Chapter 0"),
    ],
)
def test_chapter_display_name(number, title, name):
    assert ChapterInfo("s", "x", "1", number, title).display_name == name


# ------------------------------------------------------------------ registry


def test_get_unknown_source_lists_the_available_ones():
    with pytest.raises(KeyError, match="mangahub"):
        sources.get("nope")


def test_duplicate_source_key_is_rejected():
    class Impostor(MangaHub):
        pass

    with pytest.raises(ValueError, match="Duplicate source key: mangahub"):
        sources.register(Impostor)
    assert sources.available()["mangahub"] is MangaHub


def test_find_for_url():
    src, sid = sources.find_for_url("https://mangahub.io/manga/martial-peak")
    assert (src.key, sid) == ("mangahub", "martial-peak")
    src, sid = sources.find_for_url("https://www.asurascans.com/comics/solo-max-level-newbie-ce13e3a9")
    assert (src.key, sid) == ("asurascans", "solo-max-level-newbie")
    assert sources.find_for_url("https://example.com/manga/x") is None


def test_entry_point_plugins_load_and_broken_ones_are_skipped(monkeypatch, caplog):
    from manhuascraper.sources.base import Source

    class PluginSite(Source):
        key = "plugin-site"
        name = "Plugin Site"
        base_url = "https://plugin.example"

        def search(self, query, page=1):
            return []

        def get_series(self, series_id):
            raise NotImplementedError

        def get_pages(self, chapter):
            return []

    class EP:
        def __init__(self, name, target):
            self.name, self.target = name, target

        def load(self):
            if isinstance(self.target, Exception):
                raise self.target
            return self.target

    seen_groups = []

    def fake_entry_points(group):
        seen_groups.append(group)
        return [EP("broken", ImportError("missing dependency")), EP("plugin-site", PluginSite)]

    sources.available()
    monkeypatch.setattr(sources, "entry_points", fake_entry_points)
    monkeypatch.setattr(sources, "_loaded", False)
    monkeypatch.setattr(sources, "_registry", dict(sources._registry))
    found = sources.available()
    assert seen_groups == ["manhuascraper.sources"]
    assert found["plugin-site"] is PluginSite
    assert {"mangahub", "asurascans"} <= set(found)
    assert "Failed to load source plugin broken" in caplog.text


# ------------------------------------------------------------------ Asura Scans


class AsuraHttp:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, headers=None, **kw):
        self.calls.append((url, params, headers))
        path = url.removeprefix("https://api.asurascans.com/api")
        if path not in self.routes:
            raise AssertionError(f"unexpected {path}")
        return R(self.routes[path])

    def close(self):
        pass


def test_asura_search_sends_paging_and_popular_sort():
    http = AsuraHttp({"/series": {"data": []}})
    src = AsuraScans(http=http)
    src.search("", page=3)
    src.search("  solo  ")
    assert http.calls[0][1] == {"offset": 40, "limit": 20, "sort": "popular"}
    assert http.calls[1][1] == {"offset": 0, "limit": 20, "search": "solo"}
    assert http.calls[0][2]["Referer"] == "https://asurascans.com/"


def test_asura_missing_series_raises():
    src = AsuraScans(http=AsuraHttp({"/series/nope": {"series": None}}))
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")


@pytest.mark.parametrize("wrapped", [False, True])
def test_asura_series_answer_with_or_without_data_wrapper(wrapped):
    # The CDN in front of the API serves either shape for the same URL (seen live on "updater").
    info = {"slug": "updater", "title": "Updater", "status": "dropped"}
    body = {"series": info, "recommended_series": []}
    http = AsuraHttp({"/series/updater": {"data": body} if wrapped else body,
                      "/series/updater/chapters": {"data": [{"number": 1}, {"number": 2}]}})
    d = AsuraScans(http=http).get_series("updater")
    assert d.title == "Updater" and [c.number for c in d.chapters] == [1.0, 2.0]


def test_asura_metadata_fallbacks():
    src = AsuraScans(http=AsuraHttp({}))
    d = src.parse_series("x", {
        "slug": "x", "title": "X", "alternative_titles": "One • Two, Three",
        "author": "_", "artist": "Ann; Bob", "status": "completed",
        "description": "<p>Line one<br>Line two</p><p>para</p>",
    }, [{"number": "2.5", "title": " ", "published_at": "0001-01-01T00:00:00Z"}])
    assert d.alt_titles == ["One", "Two", "Three"]
    assert d.authors == [] and d.artists == ["Ann", "Bob"]
    assert d.status is SeriesStatus.COMPLETED
    assert d.url == "https://asurascans.com/comics/x"
    assert d.description == "Line one\nLine two\npara"
    ch = d.chapters[0]
    assert ch.number == 2.5 and ch.chapter_id == "2.5" and ch.title is None and ch.published_at is None


def test_asura_chapters_are_sorted():
    src = AsuraScans(http=AsuraHttp({}))
    d = src.parse_series("x", {"slug": "x", "title": "X"},
                         [{"number": n} for n in (3, 1, 2.5, 10)])
    assert [c.number for c in d.chapters] == [1, 2.5, 3, 10]


def test_asura_scrambled_pages():
    src = AsuraScans(http=AsuraHttp({}))
    pages = src.parse_pages([
        {"url": "https://cdn/1.webp"},
        {"url": "https://cdn/2.webp", "tiles": [3, 1, 0, 2], "tile_cols": 2, "tile_rows": 2},
        {"url": "https://cdn/3.webp", "tiles": list(range(20))},
    ])
    assert pages[0].tiles is None
    assert (pages[1].tiles.cols, pages[1].tiles.rows, pages[1].tiles.order) == (2, 2, [3, 1, 0, 2])
    assert (pages[2].tiles.cols, pages[2].tiles.rows) == (4, 5)  # default grid


def test_asura_locked_chapters_are_never_fetched():
    http = AsuraHttp({})
    src = AsuraScans(http=http)
    with pytest.raises(SourceError, match="premium"):
        src.get_pages(ChapterInfo("asurascans", "x", "5", 5.0, locked=True))
    assert http.calls == []


def test_asura_chapter_locked_on_site_or_empty():
    src = AsuraScans(http=AsuraHttp({
        "/series/x/chapters/5": {"data": {"is_locked": True}},
        "/series/x/chapters/6": {"data": {"chapter": {"pages": []}}},
    }))
    with pytest.raises(SourceError, match="locked"):
        src.get_pages(ChapterInfo("asurascans", "x", "5", 5.0))
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("asurascans", "x", "6", 6.0))


def test_asura_lock_rules():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert is_locked({"is_locked": True}, now)
    assert not is_locked({}, now)
    assert not is_locked({"early_access_until": "0001-01-01T00:00:00Z"}, now)
    assert not is_locked({"early_access_until": "not a date"}, now)


def test_asura_url_variants():
    src = AsuraScans(http=AsuraHttp({}))
    assert src.series_id_from_url("https://asurascans.com/series/omniscient-reader-1a2b3c4d/chapter/3") == "omniscient-reader"
    assert src.series_id_from_url("https://asurascans.com/") is None
    assert src.series_id_from_url("https://evil.example/comics/x") is None


def test_html_to_text_empty():
    assert html_to_text(None) is None
    assert html_to_text("<p> </p>") is None


# ------------------------------------------------------------------ MangaHub


class GraphqlHttp:
    """Answers GraphQL POSTs from a list of bodies, records the access keys used."""

    def __init__(self, bodies, cookie=None):
        self.bodies = list(bodies)
        self.keys = []
        self.gets = []
        self._cookie = cookie

    def post(self, url, json=None, headers=None, **kw):
        assert url == "https://mangahub.io/graphql"
        self.keys.append(headers["x-mhub-access"])
        self.last_query = json["query"]
        return R(self.bodies.pop(0))

    def get(self, url, **kw):
        self.gets.append(url)
        return R({})

    def set_cookie(self, *a):
        pass

    def cookie(self, name):
        return self._cookie

    def close(self):
        pass


RATE_LIMITED = {"errors": [{"message": "API rate limit exceeded"}]}


def test_mangahub_refreshes_key_when_rate_limited():
    http = GraphqlHttp([RATE_LIMITED, {"data": {"search": {"rows": []}}}], cookie="fresh-key")
    src = MangaHub(http=http)
    assert src.search("x") == []
    assert http.keys[1] == "fresh-key" != http.keys[0]
    assert http.gets  # opened a chapter page to get the new key


def test_mangahub_falls_back_to_a_random_key():
    http = GraphqlHttp([RATE_LIMITED, RATE_LIMITED, {"data": {"search": {"rows": []}}}], cookie=None)
    MangaHub(http=http).search("x")
    assert len(set(http.keys)) == 2  # same key after a failed refresh, then a new random one
    assert http.keys[2] != http.keys[0]


def test_mangahub_gives_up_after_three_tries():
    http = GraphqlHttp([RATE_LIMITED] * 3)
    with pytest.raises(SourceError, match="rate limit"):
        MangaHub(http=http).search("x")


def test_mangahub_other_errors_are_not_retried():
    http = GraphqlHttp([{"errors": [{"message": "Cannot query field 'foo'"}]}])
    with pytest.raises(SourceError, match="Cannot query field"):
        MangaHub(http=http).search("x")
    assert len(http.keys) == 1


def test_mangahub_search_rows_and_quoting():
    http = GraphqlHttp([{"data": {"search": {"rows": [
        {"title": "Martial Peak", "slug": "martial-peak", "image": "mn/martial-peak.jpg"},
        {"title": "No Cover", "slug": "no-cover", "image": ""},
    ]}}}])
    results = MangaHub(http=http).search('say "hi"', page=2)
    assert 'q: "say \\"hi\\""' in http.last_query and "offset: 30" in http.last_query
    assert results[0].cover_url == "https://thumb.mghcdn.com/mn/martial-peak.jpg"
    assert results[0].url == "https://mangahub.io/manga/martial-peak"
    assert results[1].cover_url is None


def test_mangahub_missing_series_and_pages():
    src = MangaHub(http=GraphqlHttp([{"data": {"manga": None}}, {"data": {"chapter": {"pages": ""}}}]))
    with pytest.raises(SourceError, match="not found"):
        src.get_series("nope")
    with pytest.raises(SourceError, match="No pages"):
        src.get_pages(ChapterInfo("mangahub", "nope", "1", 1.0))


def test_mangahub_real_fixture_via_get_series():
    body = json.loads((FIX / "mangahub_manga.json").read_text())
    d = MangaHub(http=GraphqlHttp([body])).get_series("martial-peak")
    assert d.status is SeriesStatus.ONGOING
    assert d.chapters[0].published_at == datetime(2025, 12, 8, 15, 43, 19, tzinfo=timezone.utc)
    assert d.chapters[0].url == "https://mangahub.io/chapter/martial-peak/chapter-3860"


def test_mangahub_half_chapter_number_in_query():
    http = GraphqlHttp([{"data": {"chapter": {"pages": '["https://x/1.png"]'}}}])
    pages = MangaHub(http=http).get_pages(ChapterInfo("mangahub", "s", "10.5", 10.5))
    assert "number: 10.5" in http.last_query
    assert pages[0].url == "https://x/1.png" and pages[0].headers["Referer"] == "https://mangahub.io/"


def test_parse_page_list_shapes():
    assert parse_page_list('{"1": "a/1.jpg", "2": "/a/2.jpg"}') == [
        "https://imgx.mghcdn.com/a/1.jpg", "https://imgx.mghcdn.com/a/2.jpg"]
    assert parse_page_list('"nonsense"') == []
