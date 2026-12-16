"""Comizy (comizy.io), the site mangabuddy.com now redirects to.

A Next.js site: every page carries its data as JSON in
``<script id="__NEXT_DATA__">``, so we read that instead of the HTML.

* Search: ``/search?q=&page=``  -> ``pageProps.ssrItems`` (24 per page). With
  no query it lists recently updated series.
* Series: ``/<slug>``           -> ``pageProps.initialManga`` (metadata, and the
  site's own id in ``mangaHsid``). That page only holds the newest 50
  chapters, so the full list comes from the site's API:
  ``api.comizy.io/titles/<id>/chapters``.
* Pages: ``/<slug>/<chapter-slug>`` -> ``pageProps.initialChapter.images``.
  (The API's own image list is cut short, the reader page is not.) The image
  CDN (``xN.cmzcdna.site``, ``xN.cmzcdnb.site``; ``xN.cmzcdn.org`` before
  December 2026) answers a Cloudflare 403 without a ``Referer`` from comizy.io,
  and, since 15 December 2026, to a browser-like client whose request does not
  say it is for an image (``Sec-Fetch-Dest: image``), as a page's ``<img>`` would.

The series id is the slug and the chapter id is the chapter's slug, both as in
the site's links. Chapter numbers come from the chapter name ("Chapter 12.5");
the site's own ``number`` field is only a running count. Entries without a
number (notices, announcements) are left out, and when two entries share a
number the first upload is kept, so chapter ids stay the same between checks.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any

from . import register
from .asurascans import _parse_date, html_to_text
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
from .http import HttpError

BASE_URL = "https://comizy.io"
API_URL = "https://api.comizy.io"
_HOSTS = {"comizy.io", "www.comizy.io", "mangabuddy.com", "www.mangabuddy.com"}
#: First parts of site paths that are not series.
_RESERVED = {
    "search", "home", "latest", "genres", "genre", "tags", "authors", "lists", "ranking", "filters",
    "auth", "about", "contact", "dmca", "terms", "privacy-policy", "user", "users", "bookmarks",
    "history", "api", "static", "_next",
}
#: What a browser sends for an ``<img>`` on comizy.io; the image CDN turns other requests away.
IMAGE_HEADERS = {
    "Referer": f"{BASE_URL}/",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "cross-site",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
#: An optional volume ("Vol.2 Chapter 132", ``vol-2-chapter-132``) comes before the chapter.
_VOLUME = r"(?:vol(?:ume)?\.?\s*\d+\s*[,:-]?\s*)?"
_NAME_NUMBER = re.compile(
    r"^\s*" + _VOLUME + r"(?:chapter|ch\.?|episode|ep\.?)\s*[:.#-]?\s*(\d+(?:[.,]\d+)?)\b", re.I)
_SLUG_NUMBER = re.compile(r"^(?:vol(?:ume)?-\d+-)?(?:chapter|ch|episode|ep)-(\d+)(?:-(\d+))?$", re.I)
_HAS_VOLUME = re.compile(r"^\s*vol(?:ume)?\b", re.I)


def chapter_number(name: str | None, slug: str | None = None) -> float | None:
    """``Chapter 12.5`` -> 12.5; falls back to the slug (``chapter-12-5``). None for notices."""
    m = _NAME_NUMBER.search(name or "")
    if m:
        return float(m.group(1).replace(",", "."))
    m = _SLUG_NUMBER.match((slug or "").strip())
    if m:
        return float(f"{m.group(1)}.{m.group(2)}" if m.group(2) else m.group(1))
    return None


def next_data(html: str) -> dict[str, Any]:
    """The ``pageProps`` of a Next.js page."""
    m = _NEXT_DATA.search(html or "")
    if not m:
        raise SourceError("Comizy answered with a page we do not understand (no page data)")
    try:
        return json.loads(m.group(1))["props"]["pageProps"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(f"Comizy page data could not be read: {exc}") from exc


def _names(items: list[Any] | None) -> list[str]:
    out = []
    for item in items or []:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            out.append(name.strip())
    return out


def _person(name: str) -> str:
    """``Jang Sung-Rak (장성락)`` -> ``Jang Sung-Rak``; ``추공 (Chugong)`` -> ``Chugong``."""
    m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", name)
    if not m:
        return name
    outer, inner = m.group(1).strip(), m.group(2).strip()
    if re.search(r"[A-Za-z]", outer) or not re.search(r"[A-Za-z]", inner):
        return outer or name
    return inner


def _people(items: list[Any] | None) -> list[str]:
    return list(dict.fromkeys(_person(n) for n in _names(items)))


@register
class Comizy(Source):
    key = "comizy"
    name = "Comizy"
    base_url = BASE_URL
    rate_limit = 2.0
    download_chapters = 5
    download_pages = 6
    image_rate_limit = 20.0

    # -- helpers -----------------------------------------------------------

    def _page(self, path: str, **params: Any) -> dict[str, Any]:
        resp = self.http.get(f"{BASE_URL}{path}", params=params or None, headers={"Referer": f"{BASE_URL}/"})
        return next_data(resp.text)

    def _api(self, path: str) -> Any:
        resp = self.http.get(f"{API_URL}{path}", headers={
            "Accept": "application/json", "Origin": BASE_URL, "Referer": f"{BASE_URL}/"})
        try:
            body = resp.json()
        except Exception as exc:
            raise SourceError(f"Comizy's API answered with something that is not JSON: {exc}") from exc
        if not isinstance(body, dict) or not body.get("success"):
            raise SourceError((body or {}).get("message") if isinstance(body, dict) else "Comizy's API failed")
        return body.get("data") or {}

    @staticmethod
    def _slug(item: dict[str, Any]) -> str:
        return (item.get("slug") or (item.get("url") or "").strip("/").split("/")[0]).strip()

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params: dict[str, Any] = {}
        if query.strip():
            params["q"] = query.strip()
        if page > 1:
            params["page"] = page
        props = self._page("/search", **params)
        return self.parse_search(props)

    def parse_search(self, props: dict[str, Any]) -> list[SeriesSummary]:
        results = []
        for item in props.get("ssrItems") or []:
            slug = self._slug(item)
            # Raw (untranslated) uploads are no use to an English library.
            if not slug or not item.get("name") or item.get("isRaw") or item.get("isDeleted"):
                continue
            results.append(SeriesSummary(
                source=self.key,
                series_id=slug,
                title=item["name"].strip(),
                cover_url=item.get("cover"),
                url=f"{BASE_URL}/{slug}",
            ))
        return results

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        try:
            props = self._page(f"/{urllib.parse.quote(series_id)}")
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Series not found on Comizy: {series_id}") from exc
            raise
        manga = props.get("initialManga")
        if not manga:
            raise SourceError(f"Series not found on Comizy: {series_id}")
        chapters = manga.get("chapters") or []
        site_id = props.get("mangaHsid") or manga.get("id")
        if site_id:
            # The page only lists the newest 50; the API has all of them.
            data = self._api(f"/titles/{urllib.parse.quote(str(site_id))}/chapters")
            if isinstance(data.get("chapters"), list) and data["chapters"]:
                chapters = data["chapters"]
        return self.parse_series(series_id, manga, chapters)

    def parse_series(self, series_id: str, manga: dict[str, Any], chapters: list[dict[str, Any]]) -> SeriesDetails:
        title = (manga.get("name") or "").strip()
        alts = [a for a in dict.fromkeys(_names(manga.get("altNames") or manga.get("alt_names"))) if a != title]
        genres = _names(manga.get("genres"))
        kind = (manga.get("type") or {}).get("name") if isinstance(manga.get("type"), dict) else None
        if kind and kind.lower() not in (g.lower() for g in genres):
            genres.append(kind.title())
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=f"{BASE_URL}/{series_id}",
            cover_url=manga.get("cover"),
            description=html_to_text(manga.get("summary")),
            authors=_people(manga.get("authors")),
            artists=_people(manga.get("artists")),
            genres=genres,
            alt_titles=alts,
            status=SeriesStatus.parse(manga.get("status")),
            chapters=self.parse_chapters(series_id, chapters),
        )

    def parse_chapters(self, series_id: str, items: list[dict[str, Any]]) -> list[ChapterInfo]:
        # Oldest upload first, so it keeps its number when a second copy turns
        # up later; chapter ids must not change between checks. Entries named
        # "Vol.2 Chapter 132" were left out before 4.11.1, so they only fill a
        # number no plain "Chapter 132" has, and a chapter already in the
        # library keeps its id.
        def order(item: dict[str, Any]) -> tuple:
            return (bool(_HAS_VOLUME.match(item.get("name") or item.get("slug") or "")),
                    _parse_date(item.get("updated_at") or item.get("updatedAt")) or _EPOCH,
                    item.get("number") or 0)

        by_number: dict[float, ChapterInfo] = {}
        for item in sorted(items, key=order):
            slug = (item.get("slug") or "").strip()
            number = chapter_number(item.get("name"), slug)
            if not slug or number is None or number in by_number:
                continue
            name = (item.get("name") or "").strip()
            # "Chapter 12 : The Return" -> "The Return"; a bare "Chapter 12" has no title.
            title = re.sub(_NAME_NUMBER, "", name).strip(" :-–") or None
            by_number[number] = ChapterInfo(
                source=self.key,
                series_id=series_id,
                chapter_id=slug,
                number=number,
                title=title,
                published_at=_parse_date(item.get("updated_at") or item.get("updatedAt")),
                url=f"{BASE_URL}/{series_id}/{slug}",
            )
        return sorted(by_number.values(), key=lambda c: c.number)

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        path = f"/{urllib.parse.quote(chapter.series_id)}/{urllib.parse.quote(chapter.chapter_id)}"
        try:
            props = self._page(path)
        except HttpError as exc:
            if exc.status == 404:
                raise SourceError(f"Chapter {chapter.number_str} is gone from Comizy") from exc
            raise
        pages = self.parse_pages(props)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on Comizy")
        return pages

    @staticmethod
    def parse_pages(props: dict[str, Any]) -> list[PageInfo]:
        chapter = props.get("initialChapter") or {}
        urls = [u for u in chapter.get("images") or [] if isinstance(u, str) and u.startswith("http")]
        if not urls:
            urls = [p.get("url") for p in chapter.get("pages") or [] if isinstance(p, dict) and p.get("url")]
        return [PageInfo(index=i, url=u, headers=dict(IMAGE_HEADERS)) for i, u in enumerate(urls)]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """``/latest``: 24 series a page, newest update first, each with its three newest chapters."""
        out: list[LatestUpdate] = []
        for page in range(1, max_pages + 1):
            props = self._page("/latest", **({"page": page} if page > 1 else {}))
            found, older = self.parse_latest(props, since)
            out.extend(found)
            if older or not (props.get("pagination") or {}).get("has_next", bool(props.get("items"))):
                break
        return out

    def parse_latest(self, props: dict[str, Any], since: datetime) -> tuple[list[LatestUpdate], bool]:
        """(updates, reached series older than ``since``)."""
        out: list[LatestUpdate] = []
        for item in props.get("items") or []:
            updated = _parse_date(item.get("updatedAt"))
            if updated is not None and updated < since:
                return out, True
            slug = self._slug(item)
            if not slug or not item.get("name") or item.get("isDeleted"):
                continue
            chapters = item.get("latestChapters") or []
            if isinstance(chapters, str):
                try:
                    chapters = json.loads(chapters)
                except ValueError:
                    chapters = []
            numbers = set()
            for ch in chapters if isinstance(chapters, list) else []:
                when = _parse_date(ch.get("date"))
                n = chapter_number(ch.get("name"), ch.get("slug"))
                if n is not None and (when is None or when >= since):
                    numbers.add(n)
            out.append(LatestUpdate(
                source=self.key, series_id=slug, title=item["name"].strip(), numbers=sorted(numbers),
                updated_at=updated, alt_titles=_names(item.get("altNames")), url=f"{BASE_URL}/{slug}",
                cover_url=item.get("cover"), adult=bool(item.get("isAdult")), raw=bool(item.get("isRaw")),
                machine_translated=bool(item.get("isMtl"))))
        return out, False

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if not parts or parts[0].lower() in _RESERVED:
            return None
        return urllib.parse.unquote(parts[0])

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        series_id = self.series_id_from_url(url)
        if not series_id:
            return None
        parts = [p for p in urllib.parse.urlparse(url).path.split("/") if p]
        number = chapter_number(None, parts[1]) if len(parts) > 1 else None
        return (series_id, number) if number is not None else None
