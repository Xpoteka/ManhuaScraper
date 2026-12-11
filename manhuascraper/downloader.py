"""Turns a chapter into a CBZ file.

Layout (what Komga and Kavita expect)::

    <library>/<Series Title>/cover.jpg
    <library>/<Series Title>/<Series Title> - Ch. 0001.cbz

Each CBZ holds the page images (``001.jpg`` ...) and a ``ComicInfo.xml``
with the series metadata.
"""

from __future__ import annotations

import io
import logging
import re
import shutil
import tempfile
import threading
import zipfile
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image

from .config import stored_path
from .db import Chapter, Series
from .indexers.base import Indexer
from .sources.base import ChapterInfo, PageInfo, Source, SourceError, TileLayout
from .sources.http import first_in_line

log = logging.getLogger(__name__)

_IMAGE_TYPES = {
    b"\xff\xd8\xff": "jpg",
    b"\x89PNG": "png",
    b"GIF8": "gif",
}


def safe_name(name: str, max_len: int = 150) -> str:
    """Make a string safe for use as a file or folder name on any OS."""
    name = re.sub(r"\s+", " ", name)  # tabs and newlines become spaces first
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().rstrip(".")
    return name[:max_len] or "Untitled"


def chapter_filename(series_title: str, number: float, title: str | None = None) -> str:
    whole = int(number)
    frac = f"{number - whole:.2f}".lstrip("0").rstrip("0").rstrip(".") if number != whole else ""
    name = f"{safe_name(series_title)} - Ch. {whole:04d}{frac}"
    return name + ".cbz"


def image_ext(data: bytes) -> str:
    for magic, ext in _IMAGE_TYPES.items():
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    raise SourceError("Downloaded file is not an image")


def unscramble(data: bytes, layout: TileLayout) -> bytes:
    """Rebuild an image that was cut into tiles and shuffled.

    Source tile ``i`` (row-major) belongs at position ``layout.order[i]``.
    """
    img = Image.open(io.BytesIO(data))
    img.load()
    tw, th = img.width // layout.cols, img.height // layout.rows
    out = Image.new(img.mode if img.mode in ("RGB", "RGBA", "L") else "RGB", (tw * layout.cols, th * layout.rows))
    for src, dst in enumerate(layout.order):
        sx, sy = (src % layout.cols) * tw, (src // layout.cols) * th
        dx, dy = (dst % layout.cols) * tw, (dst // layout.cols) * th
        out.paste(img.crop((sx, sy, sx + tw, sy + th)), (dx, dy))
    buf = io.BytesIO()
    out.save(buf, "WEBP", quality=95)
    return buf.getvalue()


def comic_info_xml(series: Series, chapter: Chapter, page_count: int, web: str | None = None,
                   name: str | None = None, volume: str | None = None) -> str:
    """ComicInfo.xml for one chapter. ``name`` / ``volume``: from MangaDex when the sites gave none."""
    def tag(name: str, value: object | None) -> str:
        if value is None or value == "" or value == []:
            return ""
        return f"  <{name}>{escape(str(value))}</{name}>\n"

    number = f"{chapter.number:g}"
    pub = chapter.published_at
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ComicInfo xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n'
        + tag("Title", chapter.title or name or f"Chapter {number}")
        + tag("Series", series.file_title)
        + tag("LocalizedSeries", series.title if series.title != series.file_title else None)
        + tag("Number", number)
        + tag("Volume", volume if volume and str(volume).isdigit() else None)
        + tag("Summary", series.description)
        + tag("Year", pub.year if pub else None)
        + tag("Month", pub.month if pub else None)
        + tag("Day", pub.day if pub else None)
        + tag("Writer", ", ".join(series.authors or []))
        + tag("Penciller", ", ".join(series.artists or []))
        + tag("Genre", ", ".join(series.genres or []))
        + tag("Web", web or series.url)
        + tag("PageCount", page_count)
        + tag("LanguageISO", "en")
        + tag("Format", "Web Comic")
        + tag("AgeRating", "Adults Only 18+" if series.adult else None)
        + "</ComicInfo>\n"
    )


class Downloader:
    def __init__(self, library_dir: Path, latest_dir: Path | None = None,
                 extra_roots: dict[int, Path] | None = None) -> None:
        self.library_dir = Path(library_dir)
        self.latest_dir = Path(latest_dir) if latest_dir is not None else None
        #: The root folders (4.8.0): the Library's own dict, so changes in Settings apply at once.
        self.extra_roots = extra_roots if extra_roots is not None else {}

    def series_dir(self, series: Series) -> Path:
        return stored_path(self.library_dir, self.latest_dir, series.folder or safe_name(series.title), self.extra_roots)

    def fetch_image(self, source: Source | Indexer, page: PageInfo) -> bytes:
        http = getattr(source, "image_http", None) or source.http
        resp = http.get(page.url, headers={"Accept": "image/avif,image/webp,image/*,*/*;q=0.8", **page.headers})
        data = resp.content
        image_ext(data)  # raises if we got an HTML error page instead
        if page.tiles:
            data = unscramble(data, page.tiles)
        return data

    def save_cover(self, source: Source | Indexer, series: Series) -> Path | None:
        """Save the series cover; ``source`` is whatever site or indexer the cover URL belongs to."""
        if not series.cover_url:
            return None
        folder = self.series_dir(series)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            data = self.fetch_image(source, PageInfo(0, series.cover_url, {"Referer": source.base_url + "/"}))
        except Exception as exc:  # a missing cover must not fail the chapter
            log.warning("Cover download failed for %s: %s", series.title, exc)
            return None
        for old in folder.glob("cover.*"):
            old.unlink()
        path = folder / f"cover.{image_ext(data)}"
        path.write_bytes(data)
        return path

    def download_chapter(
        self,
        source: Source,
        series: Series,
        chapter: Chapter,
        info: ChapterInfo,
        progress=None,  # callable(done, total, bytes)
        workers: int | None = None,
        name: str | None = None,
        volume: str | None = None,
    ) -> tuple[Path, int]:
        """Download ``chapter`` from ``source``, using that site's release ``info``.

        Up to ``workers`` page images (default: the source's setting) are
        fetched at the same time; the source's image rate limit still applies.
        """
        with first_in_line():  # ahead of the library check and the feeds on this site
            pages = source.get_pages(info)
        if not pages:
            raise SourceError("Chapter has no pages")

        folder = self.series_dir(series)
        folder.mkdir(parents=True, exist_ok=True)

        results = self._fetch_pages(source, pages, workers or getattr(source, "download_pages", 1), progress)

        target = folder / chapter_filename(series.file_title, chapter.number)
        width = max(3, len(str(len(pages))))
        # Write to a temp file first so a crash never leaves a half-written CBZ.
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as tmp:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zf:
                for n, idx in enumerate(sorted(results), start=1):
                    data = results[idx]
                    zf.writestr(f"{n:0{width}d}.{image_ext(data)}", data)
                zf.writestr("ComicInfo.xml", comic_info_xml(series, chapter, len(results), info.url, name, volume))
        shutil.move(tmp.name, target)
        return target, len(results)

    def _fetch_pages(self, source: Source, pages: list[PageInfo], workers: int, progress) -> dict[int, bytes]:
        results: dict[int, bytes] = {}
        lock = threading.Lock()
        size = [0]

        def one(page: PageInfo) -> None:
            data = self.fetch_image(source, page)
            with lock:
                results[page.index] = data
                size[0] += len(data)
                if progress:
                    progress(len(results), len(pages), size[0])

        workers = max(1, min(workers, len(pages)))
        if workers == 1:
            for page in pages:
                one(page)
            return results
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="pages")
        try:
            futures = [pool.submit(one, p) for p in pages]
            finished, _ = wait(futures, return_when=FIRST_EXCEPTION)
            for f in finished:
                if f.exception():
                    raise f.exception()  # one bad page fails the chapter; the rest are cancelled
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return results
