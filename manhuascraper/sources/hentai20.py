"""Hentai20 (hentai20.io): 18+ manhwa in English, on the WordPress "MangaReader" theme.

* Search: ``/page/<n>/?s=`` (cards in ``.listupd .bs``); popular: ``/manga/?order=popular``.
* Series: ``/manga/<slug>/``: title in ``h1.entry-title``, facts in
  ``table.infotable``, chapters in ``#chapterlist li[data-num]`` (newest first,
  dates like ``November 26, 2026``).
* Pages: ``/<chapter-slug>/``: the reader is started with
  ``ts_reader.run({...})``, whose ``sources[0].images`` lists the page images
  (on ``img.hentai1.io``).

The series id is the slug, the chapter id the chapter page's slug
(``secret-class-chapter-324-5``). Everything on the site is 18+.
"""

from __future__ import annotations

import json
import re
import urllib.parse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import register
from .base import (
    LatestUpdate,
    ChapterInfo,
    PageInfo,
    SeriesDetails,
    SeriesStatus,
    SeriesSummary,
    Source,
    SourceError,
)
from .common import chapter_number, chapter_title, is_raw, parse_date
from .http import HttpError

BASE_URL = "https://hentai20.io"
_HOSTS = {"hentai20.io", "www.hentai20.io"}
_READER = re.compile(r"ts_reader\.run\((\{.*?\})\);", re.S)
_THUMB_SIZE = re.compile(r"-\d+x\d+(?=\.\w+$)")


def _text(node) -> str:
    return " ".join(node.text().split()) if node is not None else ""


@register
class Hentai20(Source):
    key = "hentai20"
    name = "Hentai20"
    base_url = BASE_URL
    adult = True
    rate_limit = 2.0
    download_chapters = 5
    download_pages = 6
    image_rate_limit = 20.0

    def _get(self, path: str, **params) -> str:
        return self.http.get(f"{BASE_URL}{path}", params=params or None, headers={"Referer": f"{BASE_URL}/"}).text

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        if not query.strip():
            return self.parse_search(self._get("/manga/", order="popular", **({"page": page} if page > 1 else {})))
        path = f"/page/{page}/" if page > 1 else "/"
        return self.parse_search(self._get(path, s=query.strip()))

    def parse_search(self, html: str) -> list[SeriesSummary]:
        results: dict[str, SeriesSummary] = {}
        # Only the result list: the sidebar has popular series too.
        for a in HTMLParser(html).css(".listupd .bs .bsx a[href]"):
            slug = self.series_id_from_url(a.attrs["href"])
            title = _text(a.css_first(".tt")) or (a.attrs.get("title") or "").strip()
            if not slug or not title or slug in results or is_raw(title, slug):
                continue
            img = a.css_first("img")
            cover = img.attrs.get("src") if img is not None else None
            results[slug] = SeriesSummary(self.key, slug, title, _THUMB_SIZE.sub("", cover) if cover else None,
                                          f"{BASE_URL}/manga/{slug}/")
        return list(results.values())

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        try:
            html = self._get(f"/manga/{urllib.parse.quote(series_id)}/")
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Series not found on Hentai20: {series_id}") from exc
            raise
        return self.parse_series(series_id, html)

    def parse_series(self, series_id: str, html: str) -> SeriesDetails:
        tree = HTMLParser(html)
        title = _text(tree.css_first("h1.entry-title"))
        if not title:
            raise SourceError(f"Series not found on Hentai20: {series_id}")
        info = {}
        for tr in tree.css("table.infotable tr"):
            cells = tr.css("td")
            if len(cells) == 2:
                info[_text(cells[0]).lower()] = _text(cells[1])
        img = tree.css_first(".thumb img")
        cover = img.attrs.get("src") if img is not None else None
        genres = [_text(a) for a in tree.css(".seriestugenre a, .mgen a") if _text(a)]
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=f"{BASE_URL}/manga/{series_id}/",
            cover_url=_THUMB_SIZE.sub("", cover) if cover else None,
            description=_text(tree.css_first('[itemprop="description"]')) or None,
            genres=genres,
            status=SeriesStatus.parse(info.get("status")),
            chapters=self.parse_chapters(series_id, tree),
            adult=True,
        )

    def parse_chapters(self, series_id: str, tree: HTMLParser) -> list[ChapterInfo]:
        by_number: dict[float, ChapterInfo] = {}
        for li in reversed(tree.css("#chapterlist li")):
            a = li.css_first("a[href]")
            if a is None:
                continue
            slug = a.attrs["href"].rstrip("/").split("/")[-1]
            name = _text(li.css_first(".chapternum"))
            number = chapter_number(name, slug)
            if number is None:
                try:
                    number = float(li.attrs.get("data-num") or "")
                except ValueError:
                    continue
            if number in by_number:
                continue
            by_number[number] = ChapterInfo(
                source=self.key, series_id=series_id, chapter_id=slug, number=number, title=chapter_title(name),
                published_at=parse_date(_text(li.css_first(".chapterdate"))), url=f"{BASE_URL}/{slug}/",
            )
        return sorted(by_number.values(), key=lambda c: c.number)

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        try:
            html = self._get(f"/{urllib.parse.quote(chapter.chapter_id)}/")
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Chapter {chapter.number_str} is gone from Hentai20") from exc
            raise
        pages = self.parse_pages(html)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on Hentai20")
        return pages

    @staticmethod
    def parse_pages(html: str) -> list[PageInfo]:
        m = _READER.search(html)
        urls: list[str] = []
        if m:
            try:
                data = json.loads(m.group(1))
                for src in data.get("sources") or []:
                    urls = [u for u in src.get("images") or [] if isinstance(u, str) and u.startswith("http")]
                    if urls:
                        break
            except ValueError:
                urls = []
        if not urls:  # no script: the images may be in the page itself
            urls = [i.attrs.get("src", "") for i in HTMLParser(html).css("#readerarea img")]
            urls = [u.strip() for u in urls if u.strip().startswith("http")]
        headers = {"Referer": f"{BASE_URL}/"}
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(dict.fromkeys(urls))]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True
    #: The update list shows no dates: each check reads this many pages (20 series each).
    latest_pages = 2

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        out: dict[str, LatestUpdate] = {}
        for page in range(1, min(max_pages, self.latest_pages) + 1):
            found = self.parse_latest(self._get("/manga/", order="update", **({"page": page} if page > 1 else {})))
            for up in found:
                out.setdefault(up.series_id, up)
            if not found:
                break
        return list(out.values())

    def parse_latest(self, html: str) -> list[LatestUpdate]:
        out = []
        for a in HTMLParser(html).css(".listupd .bs .bsx a[href]"):
            slug = self.series_id_from_url(a.attrs["href"])
            title = _text(a.css_first(".tt")) or (a.attrs.get("title") or "").strip()
            if not slug or not title or is_raw(title, slug):
                continue
            n = chapter_number(_text(a.css_first(".epxs")))
            img = a.css_first("img")
            cover = img.attrs.get("src") if img is not None else None
            out.append(LatestUpdate(source=self.key, series_id=slug, title=title, numbers=[n] if n is not None else [],
                                    url=f"{BASE_URL}/manga/{slug}/", adult=True,
                                    cover_url=_THUMB_SIZE.sub("", cover) if cover else None))
        return out

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "manga":
            return urllib.parse.unquote(parts[1])
        if len(parts) == 1:  # a chapter page: <series>-chapter-<n>
            m = re.match(r"^(.+?)-chapter-\d", parts[0])
            return m.group(1) if m else None
        return None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        parts = [p for p in urllib.parse.urlparse(url).path.split("/") if p]
        if len(parts) != 1 or not self.series_id_from_url(url):
            return None
        number = chapter_number(None, parts[0])
        return (self.series_id_from_url(url), number) if number is not None else None
