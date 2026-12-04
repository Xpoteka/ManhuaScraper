"""MangaUpdates parsing (recorded answers) and the title matching rules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import FakeResponse

from manhuascraper import indexers
from manhuascraper.indexers.mangaupdates import MangaUpdates, clean_text, parse_status
from manhuascraper.matching import best_score, normalize, search_terms, similarity
from manhuascraper.sources.base import SeriesStatus, SourceError

FIX = Path(__file__).parent / "fixtures"


class RecordedHttp:
    def __init__(self):
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("json")))
        name = "mangaupdates_search.json" if url.endswith("/search") else "mangaupdates_series.json"
        return FakeResponse(data=json.loads((FIX / name).read_text()))

    def close(self):
        pass


def test_registry_has_mangaupdates():
    assert "mangaupdates" in indexers.available()
    assert isinstance(indexers.get("mangaupdates"), MangaUpdates)
    with pytest.raises(KeyError):
        indexers.get("nope")


def test_search_parses_results_and_matched_alt_title():
    mu = MangaUpdates(RecordedHttp())
    results = mu.search("Na Honjaman Level Up")
    assert mu.http.calls[0] == ("POST", "https://api.mangaupdates.com/v1/series/search",
                                {"search": "Na Honjaman Level Up", "perpage": 25})
    first = results[0]
    assert (first.indexer, first.indexer_id, first.title, first.type) == ("mangaupdates", "15180124327",
                                                                          "Solo Leveling", "Manhwa")
    assert "Na Honjaman Level Up" in first.alt_titles  # the title the search matched on
    assert first.cover_url.startswith("https://cdn.mangaupdates.com/")
    assert any(r.type == "Novel" for r in results)


def test_series_parses_people_status_and_latest_chapter():
    s = MangaUpdates(RecordedHttp()).get_series("15180124327")
    assert s.title == "Solo Leveling" and s.indexer_id == "15180124327"
    assert "Chugong" in s.authors and s.artists and not set(s.artists) & {"Chugong"}
    assert s.status == SeriesStatus.COMPLETED and s.latest_chapter == 201 and s.type == "Manhwa"
    assert "Na Honjaman Level Up" in s.alt_titles and "Action" in s.genres
    assert "](" not in s.description and "**" not in s.description


def test_bad_ids_and_answers():
    mu = MangaUpdates(RecordedHttp())
    with pytest.raises(SourceError):
        mu.get_series("not-a-number")
    with pytest.raises(SourceError):
        mu.parse_series({"reason": "Series not found"})


def test_id_from_url():
    mu = MangaUpdates(RecordedHttp())
    assert mu.id_from_url("https://www.mangaupdates.com/series/6z1uqw7/solo-leveling") == "15180124327"
    assert mu.id_from_url("https://example.com/series/6z1uqw7") is None
    assert mu.id_from_url("https://www.mangaupdates.com/authors/abc") is None


@pytest.mark.parametrize("text,completed,expected", [
    ("200 Chapters (Complete)", True, SeriesStatus.COMPLETED),
    ("120 Chapters (Ongoing)", False, SeriesStatus.ONGOING),
    ("50 Chapters (Hiatus)", False, SeriesStatus.HIATUS),
    ("12 Chapters (Cancelled)", False, SeriesStatus.CANCELLED),
    ("", None, SeriesStatus.UNKNOWN),
    ("12 Chapters", False, SeriesStatus.ONGOING),
])
def test_parse_status(text, completed, expected):
    assert parse_status(text, completed) == expected


def test_clean_text():
    assert clean_text("A **bold** [link](https://x) &amp; <i>more</i><br>line") == "A bold link & more\nline"
    assert clean_text("") is None and clean_text(None) is None


def test_matching_rules():
    assert normalize("The Tower: Return?") == "tower return"
    assert normalize("Solo Leveling (Manhwa)") == "solo leveling"
    assert normalize("Võ Luyện Đỉnh Phong") == normalize("Vo Luyen Dinh Phong") or similarity(
        "Võ Luyện Đỉnh Phong", "Vo Luyen Dinh Phong") > 0.9
    assert similarity("Return of the Mount Hua Sect", "Return of The Mount Hua Sect") == 1.0
    assert similarity("Martial Peak", "Martial-Peak") == 1.0
    assert similarity("Martial Peak", "MartialPeak") == 0.99
    assert similarity("Martial Peak", "Martial God Asura") < 0.9
    assert similarity("", "x") == 0.0
    assert best_score(["Solo Leveling", ""], ["Na Honjaman Level Up", "Solo Leveling"]) == 1.0
    assert search_terms("Title", ["Title", "Alt One", "日本語", "Alt Two", "Alt Three", "Alt Four"]) == [
        "Title", "Alt One", "Alt Two", "Alt Three"]
