"""Parsing tests that do not touch the network."""

import base64
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from manhuascraper import sources
from manhuascraper.sources.asurascans import AsuraScans, strip_suffix
from manhuascraper.sources.base import SeriesStatus
from manhuascraper.sources.mangahub import MangaHub, decrypt_pages, parse_page_list


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def test_registry_has_builtin_sources():
    assert {"mangahub", "asurascans"} <= set(sources.available())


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


def test_chapter_from_url():
    assert MangaHub().chapter_from_url("https://mangahub.io/chapter/martial-peak/chapter-12.5") == ("martial-peak", 12.5)
    assert AsuraScans().chapter_from_url("https://asurascans.com/comics/solo-leveling-ce13e3a9/chapter/30/") == (
        "solo-leveling", 30.0)
    assert MangaHub().chapter_from_url("https://mangahub.io/manga/martial-peak") is None
    assert MangaHub().chapter_from_url("https://example.com/chapter/x/chapter-1") is None


def test_asura_keeps_real_eight_letter_words():
    assert strip_suffix("solo-leveling") == "solo-leveling"
    assert strip_suffix("30-years-since-the-prologue") == "30-years-since-the-prologue"
    assert strip_suffix("solo-max-level-newbie-ce13e3a9") == "solo-max-level-newbie"
    src = AsuraScans()
    assert src.series_id_from_url("https://asurascans.com/comics/solo-leveling") == "solo-leveling"
