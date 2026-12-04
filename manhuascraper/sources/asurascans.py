"""Asura Scans (asurascans.com).

Search goes through the JSON API at ``api.asurascans.com``. Series and
chapter pages are Astro sites: the data we need is serialized into the
``props`` attribute of ``<astro-island>`` elements. Public URLs carry a
random 8-character suffix (``/comics/<slug>-a1b2c3d4``) that changes over
time; the bare slug redirects to the current one, so we store the bare slug
as the series id.

Some chapter images are scrambled into a grid of tiles; the page list tells
us the order, and the downloader puts them back together.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime
from html import unescape
from typing import Any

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
    TileLayout,
)

API_URL = "https://api.asurascans.com/api"
PER_PAGE = 20
_RANDOM_SUFFIX = re.compile(r"-[a-z0-9]{8}$")


def strip_suffix(slug: str) -> str:
    return _RANDOM_SUFFIX.sub("", slug)


def unwrap_astro(value: Any) -> Any:
    """Decode Astro's island serialization.

    Every value is encoded as ``[type, value]``; arrays are ``[1, [items]]``.
    Plain objects are maps of such pairs.
    """
    if isinstance(value, list):
        if not value:
            return None
        if len(value) == 1 and isinstance(value[0], int):
            return None
        if len(value) == 2 and isinstance(value[0], int) and not isinstance(value[0], bool):
            return unwrap_astro(value[1])
        return [unwrap_astro(v) for v in value]
    if isinstance(value, dict):
        return {k: unwrap_astro(v) for k, v in value.items()}
    return value


def astro_prop(html: str | HTMLParser, *keys: str) -> dict[str, Any]:
    """Find the first island whose props contain all ``keys`` and decode it."""
    tree = html if isinstance(html, HTMLParser) else HTMLParser(html)
    for node in tree.css("[props]"):
        raw = node.attributes.get("props") or ""
        if all(k in raw for k in keys):
            return unwrap_astro(json.loads(unescape(raw)))
    raise SourceError(f"Could not find page data with {keys}")


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _number_str(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def _is_locked(ch: dict[str, Any]) -> bool:
    if ch.get("is_premium") or ch.get("is_locked"):
        return True
    until = _parse_date(ch.get("early_access_until"))
    return bool(until and until > datetime.now(until.tzinfo))


@register
class AsuraScans(Source):
    key = "asurascans"
    name = "Asura Scans"
    base_url = "https://asurascans.com"
    rate_limit = 1.0

    def _comic_url(self, slug: str) -> str:
        return f"{self.base_url}/comics/{slug}"

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params: dict[str, Any] = {"offset": (page - 1) * PER_PAGE, "limit": PER_PAGE}
        if query.strip():
            params["search"] = query.strip()
        else:
            params["sort"] = "popular"
        body = self.http.get(f"{API_URL}/series", params=params, headers={"Accept": "application/json"}).json()
        results = []
        for item in body.get("data") or []:
            public = item.get("public_url") or f"/comics/{item['slug']}"
            results.append(
                SeriesSummary(
                    source=self.key,
                    series_id=strip_suffix(item["slug"]),
                    title=item["title"],
                    cover_url=item.get("cover") or item.get("coverUrl"),
                    url=urllib.parse.urljoin(self.base_url, public),
                )
            )
        return results

    def get_series(self, series_id: str) -> SeriesDetails:
        resp = self.http.get(self._comic_url(series_id))
        return self.parse_series(series_id, resp.text, str(resp.url))

    def parse_series(self, series_id: str, html: str, final_url: str | None = None) -> SeriesDetails:
        tree = HTMLParser(html)
        info = astro_prop(tree, "title", "description")
        try:
            public = astro_prop(tree, "publicUrl")
            public_slug = urllib.parse.urlparse(public["publicUrl"]).path.rstrip("/").split("/")[-1]
        except (SourceError, KeyError):
            public_slug = (urllib.parse.urlparse(final_url).path.rstrip("/").split("/")[-1]
                           if final_url else series_id)
        try:
            raw_chapters = astro_prop(tree, "chapters").get("chapters") or []
        except SourceError:
            raw_chapters = []

        chapters = []
        for ch in raw_chapters:
            number = float(ch["number"])
            num = _number_str(number)
            chapters.append(
                ChapterInfo(
                    source=self.key,
                    series_id=series_id,
                    chapter_id=num,
                    number=number,
                    title=(ch.get("title") or "").strip() or None,
                    published_at=_parse_date(ch.get("created_at")),
                    url=f"{self._comic_url(public_slug)}/chapter/{num}",
                    locked=_is_locked(ch),
                )
            )
        chapters.sort(key=lambda c: c.number)

        description = info.get("description")
        if description:
            description = re.sub(r"(?i)<br\s*/?>|</p>", "\n", description)
            description = HTMLParser(description).text().strip() or None
        alt = info.get("alternativeTitles") or ""
        alt_titles = [a.strip() for a in re.split(r"[•,]", alt) if a.strip()]
        genres = [g["name"] for g in info.get("genres") or [] if isinstance(g, dict) and g.get("name")]

        def people(v: Any) -> list[str]:
            return [p.strip() for p in str(v).split(",") if p.strip()] if v else []

        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=info["title"],
            url=self._comic_url(public_slug),
            cover_url=info.get("coverUrl"),
            description=description,
            authors=people(info.get("author")),
            artists=people(info.get("artist")),
            genres=genres,
            alt_titles=alt_titles,
            status=SeriesStatus.parse(info.get("status")),
            chapters=chapters,
        )

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        if chapter.locked:
            raise SourceError(f"Chapter {chapter.number_str} is premium/early access and cannot be downloaded")
        url = chapter.url or f"{self._comic_url(chapter.series_id)}/chapter/{chapter.chapter_id}"
        resp = self.http.get(url, check=False)
        if resp.status_code == 404 and _RANDOM_SUFFIX.search(urllib.parse.urlparse(url).path.split("/")[2]):
            # The random suffix rotated; the bare slug redirects to the new one.
            url = f"{self._comic_url(chapter.series_id)}/chapter/{chapter.chapter_id}"
            resp = self.http.get(url)
        elif resp.status_code >= 400:
            raise SourceError(f"HTTP {resp.status_code} for {url}")
        pages = self.parse_pages(resp.text)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} (it may be locked)")
        return pages

    def parse_pages(self, html: str) -> list[PageInfo]:
        try:
            raw = astro_prop(html, "pages").get("pages") or []
        except SourceError:
            return []
        headers = {"Referer": f"{self.base_url}/"}
        pages = []
        for i, p in enumerate(raw):
            tiles = None
            if p.get("tiles"):
                tiles = TileLayout(cols=p.get("tile_cols") or 4, rows=p.get("tile_rows") or 5, order=list(p["tiles"]))
            pages.append(PageInfo(index=i, url=p["url"], headers=headers, tiles=tiles))
        return pages

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        host = urllib.parse.urlparse(self.base_url).hostname
        if parsed.hostname not in (host, f"www.{host}"):
            return None
        parts = parsed.path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] in ("comics", "series", "manga"):
            return strip_suffix(parts[1])
        return None
