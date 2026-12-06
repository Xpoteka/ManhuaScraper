"""Manga18fx (manga18fx.com) and its sister site Manhwa18.cc: 18+ manhwa in English.

Both run the same site software (series often share a slug, e.g.
``secret-class-01``), but they are separate sites with their own image
servers, so they are two sources: when one lacks a chapter or is down, the
other one is tried.

* Search: ``/search?q=&page=`` (cards in ``.page-item`` / ``.manga-item``).
* Series: ``/<kind>/<slug>``: metadata in ``.post-content_item`` rows, chapters
  in ``ul.row-content-chapter li`` (newest first, ``.chapter-time`` like
  ``26 Nov 26``). ``<kind>`` is ``manga`` on Manga18fx and ``webtoon`` on
  Manhwa18.cc.
* Pages: ``/<kind>/<slug>/<chapter-slug>``, images in ``.read-content img``.

The series id is the slug and the chapter id the chapter's slug
(``chapter-324-5``). Korean "raw" uploads are left out of search results.
"""

from __future__ import annotations

import re
import urllib.parse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import register
from .base import (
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


def _text(node) -> str:
    return " ".join(node.text().split()) if node is not None else ""


def _img(node) -> str | None:
    if node is None:
        return None
    for attr in ("data-src", "data-lazy-src", "src"):
        url = (node.attrs.get(attr) or "").strip()
        if url.startswith("http"):
            return url
    return None


class Manga18Base(Source):
    """The shared site software. Subclasses set the site, the path kind and the hosts."""

    kind = "manga"
    hosts: frozenset[str] = frozenset()
    popular_path = "/"
    adult = True
    network = "manga18"
    rate_limit = 2.0
    download_chapters = 3
    download_pages = 4
    image_rate_limit = 10.0

    def _get(self, path: str, **params) -> str:
        return self.http.get(f"{self.base_url}{path}", params=params or None,
                             headers={"Referer": f"{self.base_url}/"}).text

    def _series_re(self) -> re.Pattern:
        return re.compile(rf"^(?:https?://[^/]+)?/{self.kind}/([^/?#]+)/?$")

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params = {"page": page} if page > 1 else {}
        if query.strip():
            return self.parse_search(self._get("/search", q=query.strip(), **params))
        return self.parse_search(self._get(self.popular_path, **params))

    def parse_search(self, html: str) -> list[SeriesSummary]:
        series_re = self._series_re()
        results: dict[str, SeriesSummary] = {}
        for card in HTMLParser(html).css(".page-item, .manga-item"):
            link = next((a for a in card.css("a[href]") if series_re.match(a.attrs.get("href") or "")), None)
            if link is None:
                continue
            slug = series_re.match(link.attrs["href"]).group(1)
            heading = card.css_first("h3 a")
            title = _text(heading) or (link.attrs.get("title") or "").strip()
            if not title or slug in results or is_raw(title, slug):
                continue
            results[slug] = SeriesSummary(self.key, slug, title, _img(card.css_first("img")),
                                          f"{self.base_url}/{self.kind}/{slug}")
        return list(results.values())

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        try:
            html = self._get(f"/{self.kind}/{urllib.parse.quote(series_id)}")
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Series not found on {self.name}: {series_id}") from exc
            raise
        return self.parse_series(series_id, html)

    def parse_series(self, series_id: str, html: str) -> SeriesDetails:
        tree = HTMLParser(html)
        h1 = tree.css_first("h1")
        if h1 is None or (tree.css_first("ul.row-content-chapter") is None and tree.css_first(".post-content_item") is None):
            raise SourceError(f"Series not found on {self.name}: {series_id}")
        badge = any("18" in _text(s) for s in h1.css("span"))
        for span in h1.css("span"):
            span.decompose()
        title = _text(h1)
        info: dict[str, str] = {}
        for row in tree.css(".post-content_item"):
            head = _text(row.css_first(".summary-heading")).rstrip(":").lower()
            value = row.css_first(".summary-content")
            if head and value is not None:
                info[head] = _text(value)
        alts = [a.strip() for a in re.split(r"\s*[/;]\s*", info.get("alternative", "")) if a.strip()]
        genres = [_text(a) for a in tree.css(".genres-content a") if _text(a)]
        desc = tree.css_first(".dsct") or tree.css_first(".summary__content")
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=f"{self.base_url}/{self.kind}/{series_id}",
            cover_url=_img(tree.css_first(".summary_image img")),
            description=_text(desc) or None,
            authors=[_text(a) for a in tree.css(".author-content a") if _text(a)],
            artists=[_text(a) for a in tree.css(".artist-content a") if _text(a)],
            genres=genres,
            alt_titles=[a for a in dict.fromkeys(alts) if a != title],
            status=SeriesStatus.parse(info.get("status")),
            chapters=self.parse_chapters(series_id, tree),
            adult=badge,
        )

    def parse_chapters(self, series_id: str, tree: HTMLParser) -> list[ChapterInfo]:
        by_number: dict[float, ChapterInfo] = {}
        # Oldest first, so the first upload of a number keeps it and ids stay stable.
        for li in reversed(tree.css("ul.row-content-chapter li")):
            a = li.css_first("a[href]")
            if a is None:
                continue
            slug = a.attrs["href"].rstrip("/").split("/")[-1]
            name = _text(a)
            number = chapter_number(name, slug)
            if number is None or number in by_number:
                continue
            by_number[number] = ChapterInfo(
                source=self.key, series_id=series_id, chapter_id=slug, number=number, title=chapter_title(name),
                published_at=parse_date(_text(li.css_first(".chapter-time"))),
                url=f"{self.base_url}/{self.kind}/{series_id}/{slug}",
            )
        return sorted(by_number.values(), key=lambda c: c.number)

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        path = f"/{self.kind}/{urllib.parse.quote(chapter.series_id)}/{urllib.parse.quote(chapter.chapter_id)}"
        try:
            html = self._get(path)
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Chapter {chapter.number_str} is gone from {self.name}") from exc
            raise
        pages = self.parse_pages(html)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on {self.name}")
        return pages

    def parse_pages(self, html: str) -> list[PageInfo]:
        urls = [u for u in (_img(i) for i in HTMLParser(html).css(".read-content img")) if u]
        headers = {"Referer": f"{self.base_url}/"}
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(dict.fromkeys(urls))]

    # -- links -------------------------------------------------------------

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in self.hosts:
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == self.kind:
            return urllib.parse.unquote(parts[1])
        return None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        series_id = self.series_id_from_url(url)
        parts = [p for p in urllib.parse.urlparse(url).path.split("/") if p]
        number = chapter_number(None, parts[2]) if series_id and len(parts) > 2 else None
        return (series_id, number) if number is not None else None


@register
class Manga18fx(Manga18Base):
    key = "manga18fx"
    name = "Manga18fx"
    base_url = "https://manga18fx.com"
    kind = "manga"
    hosts = frozenset({"manga18fx.com", "www.manga18fx.com"})
    popular_path = "/hot-manga"


@register
class Manhwa18cc(Manga18Base):
    key = "manhwa18cc"
    name = "Manhwa18.cc"
    base_url = "https://manhwa18.cc"
    kind = "webtoon"
    hosts = frozenset({"manhwa18.cc", "www.manhwa18.cc"})
    popular_path = "/webtoons"
