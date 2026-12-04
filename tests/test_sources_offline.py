"""Parsing tests that do not touch the network."""

import base64
import json
import os
from html import escape

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from manhuascraper import sources
from manhuascraper.db import DownloadState, make_sessionmaker, upsert_series
from manhuascraper.sources.asurascans import AsuraScans, strip_suffix, unwrap_astro
from manhuascraper.sources.base import SeriesStatus
from manhuascraper.sources.mangahub import MangaHub, decrypt_pages, parse_page_list


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def astro(value):
    """Encode a Python value the way Astro serializes island props."""
    if isinstance(value, list):
        return [1, [astro(v) for v in value]]
    if isinstance(value, dict):
        return [0, {k: astro(v) for k, v in value.items()}]
    return [0, value]


def island(props: dict) -> str:
    encoded = {k: astro(v) for k, v in props.items()}
    return f'<astro-island props="{escape(json.dumps(encoded))}"></astro-island>'


def test_registry_has_builtin_sources():
    assert {"mangahub", "asurascans"} <= set(sources.available())


def test_unwrap_astro_roundtrip():
    value = {"a": [1, 2, 3], "b": {"c": "x", "d": None}, "e": [[1, 2]]}
    assert unwrap_astro({k: astro(v) for k, v in value.items()}) == value


def test_asura_parse_series_and_pages():
    html = "".join([
        island({
            "title": "Solo Leveling",
            "description": "<p>Hunter <b>story</b></p>",
            "coverUrl": "https://cdn.example/cover.webp",
            "author": "Chugong",
            "artist": "DUBU",
            "status": "completed",
            "alternativeTitles": "Na Honjaman • Only I Level Up",
            "genres": [{"name": "Action", "slug": "action"}],
        }),
        island({"publicUrl": "/comics/solo-leveling-ab12cd34", "seriesSlug": "solo-leveling"}),
        island({"chapters": [
            {"number": 2, "title": None, "created_at": "2024-01-02T00:00:00Z", "series_slug": "solo-leveling"},
            {"number": 1, "title": "Start", "created_at": "2024-01-01T00:00:00Z", "series_slug": "solo-leveling"},
            {"number": 3, "is_premium": True, "created_at": "2024-01-03T00:00:00Z"},
        ]}),
    ])
    src = AsuraScans()
    d = src.parse_series("solo-leveling", html)
    assert d.title == "Solo Leveling"
    assert d.description == "Hunter story"
    assert d.authors == ["Chugong"] and d.artists == ["DUBU"]
    assert d.genres == ["Action"]
    assert d.alt_titles == ["Na Honjaman", "Only I Level Up"]
    assert d.status is SeriesStatus.COMPLETED
    assert [c.number_str for c in d.chapters] == ["1", "2", "3"]
    assert d.chapters[0].url == "https://asurascans.com/comics/solo-leveling-ab12cd34/chapter/1"
    assert d.chapters[2].locked

    pages_html = island({"pages": [
        {"url": "https://cdn.example/1.webp"},
        {"url": "https://cdn.example/2.webp", "tiles": [3, 0, 1, 2], "tile_cols": 2, "tile_rows": 2},
    ]})
    pages = src.parse_pages(pages_html)
    assert [p.url for p in pages] == ["https://cdn.example/1.webp", "https://cdn.example/2.webp"]
    assert pages[0].tiles is None
    assert pages[1].tiles.order == [3, 0, 1, 2] and pages[1].tiles.cols == 2


def test_asura_url_parsing():
    src = AsuraScans()
    assert src.series_id_from_url("https://asurascans.com/comics/omniscient-reader-1a2b3c4d") == "omniscient-reader"
    assert src.series_id_from_url("https://mangahub.io/manga/x") is None
    assert strip_suffix("foo-bar") == "foo-bar"


def test_mangahub_decrypt_and_page_list():
    key, iv = os.urandom(32), os.urandom(12)
    plain = json.dumps({"p": "mn/martial-peak/1/", "i": ["1.jpg", "2.jpg"]}).encode()
    sealed = AESGCM(key).encrypt(iv, plain, None)
    ct, tag = sealed[:-16], sealed[-16:]
    payload = f"enc:v1:k1:{b64(iv)}:{b64(tag)}:{b64(ct)}"
    out = decrypt_pages(payload, {"keys": {"k1": b64(key)}})
    assert parse_page_list(out) == [
        "https://imgx.mghcdn.com/mn/martial-peak/1/1.jpg",
        "https://imgx.mghcdn.com/mn/martial-peak/1/2.jpg",
    ]
    assert parse_page_list('["https://x/1.png"]') == ["https://x/1.png"]


def test_mangahub_parse_series():
    src = MangaHub()
    d = src.parse_series("martial-peak", {
        "title": "Martial Peak", "status": "ongoing", "image": "mn/martial-peak.jpg",
        "author": "Momo", "artist": "Pikapi", "genres": "Action, Martial Arts",
        "description": "desc", "alternativeTitle": "Wu Lian Dian Feng; 武炼巅峰",
        "chapters": [{"number": 2, "title": "", "date": "2020-01-02"},
                     {"number": 1.5, "title": "Extra  title", "date": "2020-01-01"}],
    })
    assert d.cover_url == "https://thumb.mghcdn.com/mn/martial-peak.jpg"
    assert d.genres == ["Action", "Martial Arts"]
    assert d.alt_titles == ["Wu Lian Dian Feng", "武炼巅峰"]
    assert [c.chapter_id for c in d.chapters] == ["1.5", "2"]
    assert d.chapters[0].display_name == "Chapter 1.5 - Extra title"
    assert src.series_id_from_url("https://mangahub.io/chapter/martial-peak/chapter-3") == "martial-peak"


def test_upsert_series(tmp_path):
    Session = make_sessionmaker(str(tmp_path / "t.db"))
    src = MangaHub()
    data = {"title": "T", "status": "ongoing", "chapters": [{"number": 1, "title": "", "date": ""}]}
    with Session.begin() as s:
        series, new = upsert_series(s, src.parse_series("t", data))
        assert len(new) == 1
    data["chapters"].append({"number": 2, "title": "", "date": ""})
    with Session.begin() as s:
        series, new = upsert_series(s, src.parse_series("t", data))
        assert [c.number for c in new] == [2.0]
        assert len(series.chapters) == 2
        assert series.chapters[0].state is DownloadState.MISSING
