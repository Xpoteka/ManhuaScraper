"""Manhwa18.com: 18+ manhwa in English, with large original-quality pages.

* Search: ``/tim-kiem?q=&page=`` (cards in ``.thumb-item-flow``).
* Series: ``/manga/<slug>``: facts in ``.series-information .info-item``
  rows, cover as the background of ``.a6-ratio .content``, chapters in
  ``ul.list-chapters a`` (newest first; ``.chapter-time`` reads
  ``6194 view - 26/11/2026``).
* Pages: ``/manga/<slug>/<chapter-slug>``, images in ``#chapter-content img``.

The chapter slugs carry an id and do not spell the number cleanly
(``chapter-3245-net-99597`` is chapter 324.5), so the number comes from the
link's title (``Chapter 324.5``). The series id is the slug and the chapter
id the chapter's slug. Korean "raw" uploads are left out of search results.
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

BASE_URL = "https://manhwa18.com"
_HOSTS = {"manhwa18.com", "www.manhwa18.com"}
_BG = re.compile(r"url\(['\"]?([^'\")]+)")
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")


def _text(node) -> str:
    return " ".join(node.text().split()) if node is not None else ""


def _bg(node) -> str | None:
    if node is None:
        return None
    url = node.attrs.get("data-bg")
    if not url:
        m = _BG.search(node.attrs.get("style") or "")
        url = m.group(1) if m else None
    return url if url and url.startswith("http") else None


@register
class Manhwa18com(Source):
    key = "manhwa18com"
    name = "Manhwa18.com"
    base_url = BASE_URL
    adult = True
    rate_limit = 2.0
    #: Pages are big originals (often 3-5 MB), so fewer at a time than other sites.
    download_chapters = 2
    download_pages = 3
    image_rate_limit = 4.0

    def _get(self, path: str, **params) -> str:
        return self.http.get(f"{BASE_URL}{path}", params=params or None, headers={"Referer": f"{BASE_URL}/"}).text

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params = {"q": query.strip()}
        if page > 1:
            params["page"] = page
        return self.parse_search(self._get("/tim-kiem", **params))

    def parse_search(self, html: str) -> list[SeriesSummary]:
        results: dict[str, SeriesSummary] = {}
        for card in HTMLParser(html).css(".thumb-item-flow"):
            link = card.css_first(".series-title a[href]") or card.css_first("a[href]")
            slug = self.series_id_from_url(urllib.parse.urljoin(BASE_URL, link.attrs["href"])) if link else None
            title = (link.attrs.get("title") or _text(link)).strip() if link else ""
            if not slug or not title or slug in results or is_raw(title, slug):
                continue
            results[slug] = SeriesSummary(self.key, slug, title, _bg(card.css_first(".a6-ratio .content")),
                                          f"{BASE_URL}/manga/{slug}")
        return list(results.values())

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        try:
            html = self._get(f"/manga/{urllib.parse.quote(series_id)}")
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Series not found on Manhwa18.com: {series_id}") from exc
            raise
        return self.parse_series(series_id, html)

    def parse_series(self, series_id: str, html: str) -> SeriesDetails:
        tree = HTMLParser(html)
        title = _text(tree.css_first(".series-name"))
        if not title:
            raise SourceError(f"Series not found on Manhwa18.com: {series_id}")
        info: dict[str, list[str]] = {}
        for item in tree.css(".series-information .info-item"):
            name = _text(item.css_first(".info-name")).rstrip(":").lower()
            value = item.css_first(".info-value")
            if not name or value is None:
                continue
            links = [_text(a) for a in value.css("a") if _text(a)]
            info[name] = links or [v.strip() for v in re.split(r"\s*[,;/]\s*", _text(value)) if v.strip()]
        alts = [a for a in info.get("other name", []) if a.lower() != title.lower()]
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=f"{BASE_URL}/manga/{series_id}",
            cover_url=_bg(tree.css_first(".series-cover .content, .a6-ratio .content")),
            description=_text(tree.css_first(".summary-content")) or None,
            authors=info.get("author", []),
            genres=[g for g in info.get("genre", []) if g.lower() not in ("manhwa", "raw")],
            alt_titles=list(dict.fromkeys(alts)),
            status=SeriesStatus.parse(" ".join(info.get("status", [])).replace("On going", "ongoing")),
            chapters=self.parse_chapters(series_id, tree),
            adult=True,
        )

    def parse_chapters(self, series_id: str, tree: HTMLParser) -> list[ChapterInfo]:
        by_number: dict[float, ChapterInfo] = {}
        for a in reversed(tree.css("ul.list-chapters a[href]")):
            slug = a.attrs["href"].rstrip("/").split("/")[-1]
            name = (a.attrs.get("title") or _text(a.css_first(".chapter-name"))).strip()
            number = chapter_number(name)
            if number is None or number in by_number:
                continue
            when = _DATE.search(_text(a.css_first(".chapter-time")))
            by_number[number] = ChapterInfo(
                source=self.key, series_id=series_id, chapter_id=slug, number=number, title=chapter_title(name),
                published_at=parse_date(when.group(0)) if when else None,
                url=f"{BASE_URL}/manga/{series_id}/{slug}",
            )
        return sorted(by_number.values(), key=lambda c: c.number)

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        path = f"/manga/{urllib.parse.quote(chapter.series_id)}/{urllib.parse.quote(chapter.chapter_id)}"
        try:
            html = self._get(path)
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Chapter {chapter.number_str} is gone from Manhwa18.com") from exc
            raise
        pages = self.parse_pages(html)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on Manhwa18.com")
        return pages

    @staticmethod
    def parse_pages(html: str) -> list[PageInfo]:
        urls = []
        for img in HTMLParser(html).css("#chapter-content img"):
            url = (img.attrs.get("data-src") or img.attrs.get("src") or "").strip()
            if url.startswith("http"):
                urls.append(url)
        headers = {"Referer": f"{BASE_URL}/"}
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(dict.fromkeys(urls))]

    # -- links -------------------------------------------------------------

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "manga":
            return urllib.parse.unquote(parts[1])
        return None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        return None  # the number is not in the link (chapter-3245-net-99597 is 324.5)
