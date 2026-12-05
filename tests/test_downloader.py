"""Downloader: file names, image checks, ComicInfo.xml and CBZ writing."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest
from conftest import ImageHttp, image_bytes
from PIL import Image

from manhuascraper.db import Chapter, Series
from manhuascraper.downloader import (
    Downloader,
    chapter_filename,
    comic_info_xml,
    image_ext,
    safe_name,
)
from manhuascraper.sources.base import ChapterInfo, PageInfo, Source, SourceError, TileLayout


# ------------------------------------------------------------------ names


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("The Tower: Return?", "The Tower Return"),
        ('a<b>c"d/e\\f|g?h*i', "abcdefghi"),
        ("  lots   of\tspace  ", "lots of space"),
        ("Ends with dots...", "Ends with dots"),
        ("nul\x00and\x07bell", "nulandbell"),
        ("???", "Untitled"),
        ("", "Untitled"),
        ("武炼巅峰", "武炼巅峰"),
    ],
)
def test_safe_name(raw, expected):
    assert safe_name(raw) == expected


def test_safe_name_is_cut_to_max_length():
    assert len(safe_name("x" * 500)) == 150
    assert safe_name("abcdef", max_len=3) == "abc"


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (1, "S - Ch. 0001.cbz"),
        (0, "S - Ch. 0000.cbz"),
        (1.5, "S - Ch. 0001.5.cbz"),
        (10.25, "S - Ch. 0010.25.cbz"),
        (3862, "S - Ch. 3862.cbz"),
        (12345, "S - Ch. 12345.cbz"),
    ],
)
def test_chapter_filename(number, expected):
    assert chapter_filename("S", number) == expected


def test_whole_chapter_filenames_sort_in_reading_order():
    # Readers order by <Number> in ComicInfo.xml, so "0001.5" sorting before
    # "0001" in a plain file listing does not matter; whole numbers must sort.
    numbers = [10, 1, 2, 100, 9, 1000]
    names = sorted(chapter_filename("S", n) for n in numbers)
    assert names == [chapter_filename("S", n) for n in sorted(numbers)]


def test_chapter_filename_uses_safe_series_title():
    assert chapter_filename("What?/Why:", 2) == "WhatWhy - Ch. 0002.cbz"


# ------------------------------------------------------------------ images


@pytest.mark.parametrize("fmt, ext", [("PNG", "png"), ("JPEG", "jpg"), ("GIF", "gif"), ("WEBP", "webp")])
def test_image_ext_detects_real_images(fmt, ext):
    assert image_ext(image_bytes(fmt=fmt)) == ext


def test_image_ext_detects_avif_by_header():
    assert image_ext(b"\x00\x00\x00\x1cftypavif" + b"\x00" * 20) == "avif"


@pytest.mark.parametrize("data", [b"<!DOCTYPE html><html>", b"", b'{"error": "rate limit"}'])
def test_image_ext_rejects_error_pages(data):
    with pytest.raises(SourceError):
        image_ext(data)


# ------------------------------------------------------------------ ComicInfo


def make_rows(**chapter):
    series = Series(id=1, title="Tom & Jerry <3", url="https://demo.example/s",
                    description="Cat & mouse", authors=["A1", "A2"], artists=["B"], genres=["Action", "Comedy"],
                    folder=None)
    ch = Chapter(id=1, series_id=1, number=1.5, title=None, published_at=None)
    for k, v in chapter.items():
        setattr(ch, k, v)
    return series, ch


def test_comic_info_is_valid_escaped_xml():
    series, ch = make_rows(published_at=datetime(2025, 3, 7, tzinfo=timezone.utc))
    root = ElementTree.fromstring(comic_info_xml(series, ch, 12, "https://demo.example/s/1.5"))
    get = lambda tag: root.findtext(tag)  # noqa: E731
    assert get("Series") == "Tom & Jerry <3"
    assert get("Title") == "Chapter 1.5"
    assert get("Number") == "1.5"
    assert get("Summary") == "Cat & mouse"
    assert (get("Year"), get("Month"), get("Day")) == ("2025", "3", "7")
    assert get("Writer") == "A1, A2"
    assert get("Penciller") == "B"
    assert get("Genre") == "Action, Comedy"
    assert get("Web") == "https://demo.example/s/1.5"
    assert get("PageCount") == "12"
    assert get("LanguageISO") == "en"
    assert root.find("LocalizedSeries") is None


def test_comic_info_keeps_the_library_title_when_the_indexer_renames():
    series, ch = make_rows()
    series.library_title = "Old Name"
    root = ElementTree.fromstring(comic_info_xml(series, ch, 1))
    assert root.findtext("Series") == "Old Name"
    assert root.findtext("LocalizedSeries") == "Tom & Jerry <3"


def test_comic_info_leaves_out_empty_fields():
    series, ch = make_rows(title="The Return")
    series.description, series.authors, series.artists, series.genres = None, [], None, []
    xml = comic_info_xml(series, ch, 3)
    root = ElementTree.fromstring(xml)
    assert root.findtext("Title") == "The Return"
    for tag in ("Summary", "Writer", "Penciller", "Genre", "Year", "Month", "Day"):
        assert root.find(tag) is None, tag
    assert root.findtext("Web") == "https://demo.example/s"  # falls back to the series URL


# ------------------------------------------------------------------ CBZ


class PagesSite(Source):
    """A site whose page list the test sets directly."""

    key = "pages"
    name = "Pages"
    base_url = "https://pages.example"
    rate_limit = 0

    def __init__(self, pages):
        super().__init__(ImageHttp())
        self.pages = pages

    def search(self, query, page=1):
        return []

    def get_series(self, series_id):
        raise NotImplementedError

    def get_pages(self, chapter):
        return self.pages


def rows(tmp_path, number=1.0, cover_url="https://pages.example/cover.png"):
    series = Series(id=1, title="My Series", cover_url=cover_url,
                    authors=[], artists=[], genres=[], folder="My Series")
    ch = Chapter(id=1, series_id=1, number=number, title=None, locked=False)
    return Downloader(tmp_path), series, ch


def info(ch):
    return ChapterInfo("pages", "s", f"{ch.number:g}", ch.number, url=f"https://pages.example/s/{ch.number:g}")


def test_download_writes_pages_in_reading_order(tmp_path):
    pages = [PageInfo(i, f"https://pages.example/{i}.png") for i in (2, 0, 1)]  # out of order
    colors = {0: (255, 0, 0), 1: (0, 255, 0), 2: (0, 0, 255)}
    src = PagesSite(pages)
    src.http.get = lambda url, headers=None, **kw: type("R", (), {
        "content": image_bytes(colors[int(url.rsplit("/", 1)[1][0])]) if "cover" not in url else image_bytes()})()
    dl, series, ch = rows(tmp_path)
    progress = []

    path, count = dl.download_chapter(src, series, ch, info(ch), lambda d, t, b: progress.append((d, t)))

    assert path == tmp_path / "My Series" / "My Series - Ch. 0001.cbz"
    assert count == 3
    assert progress == [(1, 3), (2, 3), (3, 3)]
    with zipfile.ZipFile(path) as zf:
        assert zf.namelist() == ["001.png", "002.png", "003.png", "ComicInfo.xml"]
        got = [Image.open(io.BytesIO(zf.read(n))).convert("RGB").getpixel((1, 1)) for n in zf.namelist()[:3]]
    assert got == [colors[0], colors[1], colors[2]]
    assert not list((tmp_path / "My Series").glob("*.part"))


def test_download_pads_page_numbers_for_long_chapters(tmp_path):
    src = PagesSite([PageInfo(i, f"https://pages.example/{i}.png") for i in range(1000)])
    dl, series, ch = rows(tmp_path, cover_url=None)
    path, count = dl.download_chapter(src, series, ch, info(ch))
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
    assert count == 1000 and names[0] == "0001.png" and names[999] == "1000.png"


def test_download_sends_page_headers(tmp_path):
    src = PagesSite([PageInfo(0, "https://pages.example/0.png", {"Referer": "https://pages.example/"})])
    dl, series, ch = rows(tmp_path, cover_url=None)
    dl.download_chapter(src, series, ch, info(ch))
    url, headers = src.http.requests[-1]
    assert headers["Referer"] == "https://pages.example/"
    assert "image/" in headers["Accept"]


def test_download_without_pages_fails(tmp_path):
    dl, series, ch = rows(tmp_path)
    with pytest.raises(SourceError, match="no pages"):
        dl.download_chapter(PagesSite([]), series, ch, info(ch))


def test_failed_page_leaves_no_partial_cbz(tmp_path):
    src = PagesSite([PageInfo(i, f"https://pages.example/{i}.png") for i in range(3)])
    src.http.html_urls.add("https://pages.example/2.png")  # e.g. a Cloudflare page instead of an image
    dl, series, ch = rows(tmp_path, cover_url=None)
    with pytest.raises(SourceError):
        dl.download_chapter(src, series, ch, info(ch))
    folder = tmp_path / "My Series"
    assert not list(folder.glob("*.cbz")) and not list(folder.glob("*.part"))


def test_redownload_replaces_the_old_file(tmp_path):
    src = PagesSite([PageInfo(0, "https://pages.example/0.png")])
    dl, series, ch = rows(tmp_path, cover_url=None)
    first, _ = dl.download_chapter(src, series, ch, info(ch))
    src.pages = [PageInfo(i, f"https://pages.example/{i}.png") for i in range(4)]
    second, count = dl.download_chapter(src, series, ch, info(ch))
    assert first == second and count == 4
    with zipfile.ZipFile(second) as zf:
        assert len(zf.namelist()) == 5


def test_scrambled_pages_are_rebuilt(tmp_path):
    src = PagesSite([PageInfo(0, "https://pages.example/0.png", tiles=TileLayout(2, 2, [0, 1, 2, 3]))])
    dl, series, ch = rows(tmp_path, cover_url=None)
    path, _ = dl.download_chapter(src, series, ch, info(ch))
    with zipfile.ZipFile(path) as zf:
        assert zf.namelist()[0] == "001.webp"


def test_save_cover_failure_returns_none(tmp_path):
    src = PagesSite([])
    src.http.fail_urls.add("https://pages.example/cover.png")
    dl, series, _ = rows(tmp_path)
    assert dl.save_cover(src, series) is None
    assert not list((tmp_path / "My Series").glob("cover.*"))


def test_save_cover_replaces_old_cover_of_other_type(tmp_path):
    dl, series, _ = rows(tmp_path)
    folder = tmp_path / "My Series"
    folder.mkdir()
    (folder / "cover.jpg").write_bytes(b"old")
    path = dl.save_cover(PagesSite([]), series)
    assert path == folder / "cover.png"
    assert sorted(p.name for p in folder.iterdir()) == ["cover.png"]


def test_save_cover_without_url_does_nothing(tmp_path):
    dl, series, _ = rows(tmp_path, cover_url=None)
    assert dl.save_cover(PagesSite([]), series) is None
    assert not (tmp_path / "My Series").exists()


def test_series_dir_falls_back_to_title(tmp_path):
    dl, series, _ = rows(tmp_path)
    series.folder = None
    series.title = "Why? Because:"
    assert dl.series_dir(series) == tmp_path / "Why Because"
