"""PornhwaDB Reader (pornhwareader.com): 18+ manhwa in English, the reader of pornhwadb.com.

The pages are rendered on the server, so plain HTML is enough:

* Search: ``/browse?q=&page=`` (``li[data-pornhwa-id] article.cover-card``).
  It also finds a series by its other titles.
* Series: ``/series/<id>/<slug>``. The slug may be left out or be an old one:
  the site redirects. Chapters are in ``ol.chapter-list``, newest first, 100
  per page (``?page=2``). A series can have a second, *uncensored* edition of
  some chapters (``?edition=uncensored``, links end in ``-uncensored``).
* Pages: ``/series/<id>/<slug>/chapter-<n>``. Only the first three images are
  in the HTML; the full list is in the page's data (``"pages":[{"ordinal",
  "url", "kind"}]``). Scan groups' credit pages (``kind: credit``) are left out.

The series id is the number in the link; the chapter id is the last part of
the chapter link (``chapter-12`` or ``chapter-12-uncensored``). Where a
chapter exists in both editions the uncensored one is used. Everything on the
site is 18+.

The metadata of the same catalogue comes from :mod:`manhuascraper.indexers.pornhwadb`.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .. import __version__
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
from .common import parse_date
from .http import HttpError

BASE_URL = "https://pornhwareader.com"
_HOSTS = {"pornhwareader.com", "www.pornhwareader.com"}
_SERIES_PATH = re.compile(r"^/series/(\d+)(?:/([^/?#]+))?(?:/(chapter-[^/?#]+))?/?$")
_CHAPTER_REF = re.compile(r"^chapter-(\d+(?:\.\d+)?)(?:-([a-z]+))?$")
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_PAGE_OF = re.compile(r"(\d+)\s*/\s*(\d+)")
#: A series with thousands of chapters is not real; stop reading its list here.
MAX_LIST_PAGES = 30
#: Tried first for a chapter that has several editions.
PREFERRED_EDITION = "uncensored"


def _text(node) -> str:
    return " ".join(node.text().split()) if node is not None else ""


@register
class PornhwaReader(Source):
    key = "pornhwareader"
    name = "PornhwaDB Reader"
    base_url = BASE_URL
    adult = True
    # Requests that look like Chrome without being one get Cloudflare's browser
    # check here; a plain client that says who it is does not.
    impersonate = None
    user_agent = f"ManhuaScraper/{__version__}"
    rate_limit = 2.0
    download_chapters = 5
    download_pages = 6
    image_rate_limit = 20.0

    def _get(self, path: str, **params: Any) -> str:
        return self.http.get(f"{BASE_URL}{path}", params=params or None, headers={"Referer": f"{BASE_URL}/"}).text

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params: dict[str, Any] = {}
        if query.strip():
            params["q"] = query.strip()[:200]
        if page > 1:
            params["page"] = page
        return self.parse_search(self._get("/browse", **params))

    def parse_search(self, html: str) -> list[SeriesSummary]:
        out: dict[str, SeriesSummary] = {}
        for card in HTMLParser(html).css("li[data-pornhwa-id] article.cover-card"):
            link = card.css_first(".cover-title a[href]")
            m = _SERIES_PATH.match((link.attrs.get("href") or "").split("?")[0]) if link is not None else None
            title = _text(link)
            if not m or not title or m.group(1) in out:
                continue
            img = card.css_first("img")
            cover = (img.attrs.get("src") or "").strip() if img is not None else ""
            out[m.group(1)] = SeriesSummary(self.key, m.group(1), title, cover if cover.startswith("http") else None,
                                            f"{BASE_URL}{m.group(0).rstrip('/')}")
        return list(out.values())

    # -- series ------------------------------------------------------------

    def _series_page(self, series_id: str, slug: str | None = None, **params: Any) -> str:
        if not str(series_id).isdigit():
            raise SourceError(f"Not a PornhwaDB Reader series id: {series_id}")
        try:
            # Without its slug the site answers with a redirect to the full link.
            return self._get(f"/series/{series_id}" + (f"/{slug}" if slug else ""), **params)
        except HttpError as exc:
            if exc.status in (404, 410):
                raise SourceError(f"Series not found on PornhwaDB Reader: {series_id}") from exc
            raise

    def get_series(self, series_id: str) -> SeriesDetails:
        html = self._series_page(series_id)
        details, editions = self.parse_series(series_id, html)
        m = _SERIES_PATH.match(urllib.parse.urlparse(details.url or "").path)
        slug = m.group(2) if m else None
        by_edition: dict[str, list[ChapterInfo]] = {}
        # The page we already have lists the first edition (the one the site shows).
        for i, edition in enumerate(editions or [None]):
            by_edition[edition or "standard"] = self._chapters(series_id, slug, edition, html if i == 0 else None)
        details.chapters = merge_editions(by_edition)
        return details

    def _chapters(self, series_id: str, slug: str | None, edition: str | None,
                  first_page: str | None) -> list[ChapterInfo]:
        """Every chapter of one edition, reading the list page by page."""
        params = {"edition": edition} if edition else {}
        html = first_page if first_page is not None else self._series_page(series_id, slug, **params)
        chapters, pages = self.parse_chapters(series_id, html)
        for page in range(2, min(pages, MAX_LIST_PAGES) + 1):
            more, _ = self.parse_chapters(series_id, self._series_page(series_id, slug, **params, page=page))
            if not more:
                break
            chapters += more
        return chapters

    def parse_series(self, series_id: str, html: str) -> tuple[SeriesDetails, list[str]]:
        """The details of a series page (without chapters) and the editions it offers."""
        doc = HTMLParser(html)
        title = _text(doc.css_first("h1#series-title")) or _text(doc.css_first(".series-title h1"))
        if not title:
            raise SourceError(f"Series not found on PornhwaDB Reader: {series_id}")
        canonical = doc.css_first('link[rel="canonical"]')
        url = (canonical.attrs.get("href") or "").strip() if canonical is not None else ""
        if not _SERIES_PATH.match(urllib.parse.urlparse(url).path or ""):
            url = f"{BASE_URL}/series/{series_id}"
        authors, artists = [], []
        for span in doc.css(".series-title .credits > span"):
            label = _text(span).lower().lstrip("· ")
            names = [_text(a) for a in span.css("a") if _text(a)]
            if label.startswith("story"):
                authors += names
            elif label.startswith("art"):
                artists += names
            else:  # "Story & Art", "By"
                authors += names
                artists += names
        cover = doc.css_first(".series-cover img")
        cover_url = (cover.attrs.get("src") or "").strip() if cover is not None else ""
        status = SeriesStatus.UNKNOWN
        for row in doc.css("dl.series-facts > div"):
            if _text(row.css_first("dt")).lower() == "status":
                status = SeriesStatus.parse(_text(row.css_first("dd")))
        alts = [_text(dd) for dd in doc.css(".series-facts-titles dd")]
        synopsis = doc.css_first(".synopsis p")
        description = synopsis.text().strip() if synopsis is not None else ""
        editions = []
        for a in doc.css(".edition-switch a[href]"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(a.attrs.get("href") or "").query)
            if q.get("edition"):
                # The edition this page lists goes first.
                editions.insert(0 if a.attrs.get("aria-current") == "true" else len(editions), q["edition"][0])
        details = SeriesDetails(
            source=self.key,
            series_id=str(series_id),
            title=title,
            url=url,
            cover_url=cover_url if cover_url.startswith("http") else None,
            description=re.sub(r"\n{3,}", "\n\n", description) or None,
            authors=list(dict.fromkeys(authors)),
            artists=list(dict.fromkeys(artists)),
            genres=list(dict.fromkeys(_text(c) for c in doc.css(".series-genres .chip") if _text(c))),
            alt_titles=[a for a in dict.fromkeys(alts) if a and a != title],
            status=status,
            adult=True,
        )
        return details, list(dict.fromkeys(editions))

    def parse_chapters(self, series_id: str, html: str) -> tuple[list[ChapterInfo], int]:
        """The chapters listed on one page of a series, and how many pages the list has."""
        doc = HTMLParser(html)
        chapters = []
        for link in doc.css("ol.chapter-list a[href]"):
            m = _SERIES_PATH.match((link.attrs.get("href") or "").split("?")[0].split("#")[0])
            ref = _CHAPTER_REF.match(m.group(3)) if m and m.group(3) else None
            if not ref or m.group(1) != str(series_id):
                continue
            time = link.css_first("time")
            name = link.css_first(".chapter-title")
            if name is not None:
                for badge in name.css(".edition-badge"):
                    badge.decompose()
            title = _text(name)
            chapters.append(ChapterInfo(
                source=self.key, series_id=str(series_id), chapter_id=m.group(3), number=float(ref.group(1)),
                title=None if re.fullmatch(r"(?i)chapter\s+[\d.]+", title) else title or None,
                published_at=parse_date(time.attrs.get("datetime")) if time is not None else None,
                url=f"{BASE_URL}{m.group(0).rstrip('/')}",
            ))
        pages = 1
        position = _PAGE_OF.search(_text(doc.css_first(".pagination .pagination-position [aria-hidden]")))
        if position:
            pages = int(position.group(2))
        return chapters, pages

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        if not _CHAPTER_REF.match(chapter.chapter_id or "") or not str(chapter.series_id).isdigit():
            raise SourceError(f"Not a PornhwaDB Reader chapter: {chapter.chapter_id}")
        # The stored link has the series' slug; without it the site answers with a redirect.
        path = urllib.parse.urlparse(chapter.url or "").path.rstrip("/")
        m = _SERIES_PATH.match(path)
        if not m or m.group(1) != str(chapter.series_id) or m.group(3) != chapter.chapter_id:
            path = f"/series/{chapter.series_id}/-/{chapter.chapter_id}"
        try:
            html = self._get(path)
        except HttpError as exc:
            if exc.status in (404, 410):
                raise SourceError(f"Chapter {chapter.number_str} is gone from PornhwaDB Reader") from exc
            raise
        pages = self.parse_pages(html)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on PornhwaDB Reader")
        return pages

    @staticmethod
    def parse_pages(html: str) -> list[PageInfo]:
        items: list[dict[str, Any]] = []
        try:
            data = "".join(json.loads(f'"{chunk}"') for chunk in _FLIGHT.findall(html))
        except ValueError:
            data = ""
        at = data.find('"pages":[')
        if at >= 0:
            try:
                found, _ = json.JSONDecoder().raw_decode(data, at + len('"pages":'))
            except ValueError:
                found = []
            items = [p for p in found if isinstance(p, dict) and str(p.get("url") or "").startswith("http")
                     and p.get("kind") != "credit"]
            items.sort(key=lambda p: p.get("ordinal") or 0)
        urls = [p["url"] for p in items]
        if not urls:
            # Without the page data only the images the site shows at once are known.
            for img in HTMLParser(html).css(".page-box[data-ordinal] img:not(.page-lead)"):
                src = (img.attrs.get("src") or "").strip()
                if src.startswith("http"):
                    urls.append(src)
        headers = {"Referer": f"{BASE_URL}/"}
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(dict.fromkeys(urls))]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """``/latest?page=N``: series with their newest chapters and upload times."""
        out: dict[str, LatestUpdate] = {}
        quiet = 0
        for page in range(1, max_pages + 1):
            found, newest = self.parse_latest(self._get("/latest", **({"page": page} if page > 1 else {})), since)
            for up in found:
                kept = out.setdefault(up.series_id, up)
                if kept is not up:
                    kept.numbers = sorted(set(kept.numbers) | set(up.numbers))
            # The list is only roughly in date order: stop after two pages with nothing new.
            quiet = 0 if newest is not None and newest >= since else quiet + 1
            if quiet >= 2 or not found and newest is None:
                break
        return list(out.values())

    def parse_latest(self, html: str, since: datetime) -> tuple[list[LatestUpdate], datetime | None]:
        """(series with a chapter since ``since``, newest chapter time on the page)."""
        out: list[LatestUpdate] = []
        newest: datetime | None = None
        for card in HTMLParser(html).css("main article"):
            link = card.css_first("h3 a[href]")
            m = _SERIES_PATH.match((link.attrs.get("href") or "").split("?")[0]) if link is not None else None
            if not m or m.group(3):
                continue
            numbers, last = set(), None
            for li in card.css("li"):
                a, t = li.css_first("a[href]"), li.css_first("time[datetime]")
                cm = _SERIES_PATH.match((a.attrs.get("href") or "").split("?")[0]) if a is not None else None
                ref = _CHAPTER_REF.match(cm.group(3)) if cm and cm.group(3) else None
                when = parse_date(t.attrs.get("datetime")) if t is not None else None
                if when is not None and (newest is None or when > newest):
                    newest = when
                if ref and when is not None and when >= since:
                    numbers.add(float(ref.group(1)))
                    last = max(last, when) if last else when
            if not numbers:
                continue
            img = card.css_first("img")
            out.append(LatestUpdate(
                source=self.key, series_id=m.group(1), title=_text(link), numbers=sorted(numbers), updated_at=last,
                url=f"{BASE_URL}/series/{m.group(1)}" + (f"/{m.group(2)}" if m.group(2) else ""),
                cover_url=img.attrs.get("src") if img is not None else None, adult=True, kind="manhwa"))
        return out, newest

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        m = _SERIES_PATH.match(parsed.path)
        return m.group(1) if m else None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        m = _SERIES_PATH.match(parsed.path)
        ref = _CHAPTER_REF.match(m.group(3)) if m and m.group(3) else None
        return (m.group(1), float(ref.group(1))) if ref else None


def merge_editions(by_edition: dict[str, list[ChapterInfo]]) -> list[ChapterInfo]:
    """One chapter per number: the preferred edition where it exists, else the first one listed.

    The date is the earliest any edition has: an uncensored edition added
    years later must not make an old chapter look new in the calendar.
    """
    order = sorted(by_edition, key=lambda e: e != PREFERRED_EDITION)
    by_number: dict[float, ChapterInfo] = {}
    for edition in order:
        for ch in by_edition[edition]:
            kept = by_number.setdefault(ch.number, ch)
            if ch.published_at and (kept.published_at is None or ch.published_at < kept.published_at):
                kept.published_at = ch.published_at
    return sorted(by_number.values(), key=lambda c: c.number)
