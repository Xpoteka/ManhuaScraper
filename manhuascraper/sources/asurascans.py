"""Asura Scans (asurascans.com).

The website itself sits behind a Cloudflare challenge, but everything we need
comes from its public JSON API at ``api.asurascans.com/api``, which does not:

* ``GET /series?search=&offset=&limit=``           search / browse
* ``GET /series/<slug>``                           series metadata
* ``GET /series/<slug>/chapters``                  full chapter list
* ``GET /series/<slug>/chapters/<number>``         page images of a chapter

Public website URLs carry a random 8-character suffix
(``/comics/<slug>-a1b2c3d4``); the API uses the bare slug, which we store
as the series id.

Some chapter images can be scrambled into a grid of tiles; the page list then
tells us the order, and the downloader puts them back together.
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any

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
    TileLayout,
)

API_URL = "https://api.asurascans.com/api"
PER_PAGE = 20
_RANDOM_SUFFIX = re.compile(r"-[a-z0-9]{8}$")


def strip_suffix(slug: str) -> str:
    """Remove the random ``-a1b2c3d4`` ending of website URLs.

    Only endings that contain a digit are stripped, so a real last word of
    eight letters ("solo-leveling", "the-prologue") is kept.
    """
    m = _RANDOM_SUFFIX.search(slug)
    if m and any(ch.isdigit() for ch in m.group()):
        return slug[: m.start()]
    return slug


def _parse_date(value: str | None) -> datetime | None:
    if not value or value.startswith("0001-"):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _number_str(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def is_locked(ch: dict[str, Any], now: datetime | None = None) -> bool:
    """Premium chapters, and early-access ones until their window ends."""
    if ch.get("is_premium") or ch.get("is_locked"):
        return True
    until = _parse_date(ch.get("early_access_until"))
    return bool(until and until > (now or datetime.now(timezone.utc)))


def free_at(ch: dict[str, Any], now: datetime | None = None) -> datetime | None:
    """When an early-access chapter turns free; None if it is free already or nobody knows."""
    until = _parse_date(ch.get("early_access_until"))
    if until and until > (now or datetime.now(timezone.utc)):
        return until
    return None


def html_to_text(value: str | None) -> str | None:
    if not value:
        return None
    value = re.sub(r"(?i)<br\s*/?>|</p>", "\n", value)
    text = HTMLParser(value).text()
    return re.sub(r"\n{3,}", "\n\n", text).strip() or None


@register
class AsuraScans(Source):
    key = "asurascans"
    name = "Asura Scans"
    base_url = "https://asurascans.com"
    rate_limit = 2.0

    def _api(self, path: str, **params: Any) -> Any:
        resp = self.http.get(
            f"{API_URL}{path}",
            params=params or None,
            headers={"Accept": "application/json", "Origin": self.base_url, "Referer": f"{self.base_url}/"},
        )
        return resp.json()

    def _public_url(self, item: dict[str, Any]) -> str:
        return urllib.parse.urljoin(self.base_url, item.get("public_url") or f"/comics/{item['slug']}")

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params: dict[str, Any] = {"offset": (page - 1) * PER_PAGE, "limit": PER_PAGE}
        if query.strip():
            params["search"] = query.strip()
        else:
            params["sort"] = "popular"
        body = self._api("/series", **params)
        return [
            SeriesSummary(
                source=self.key,
                series_id=item["slug"],  # API slugs never carry the random ending
                title=item["title"],
                cover_url=item.get("cover") or item.get("cover_url"),
                url=self._public_url(item),
            )
            for item in body.get("data") or []
        ]

    def get_series(self, series_id: str) -> SeriesDetails:
        body = self._api(f"/series/{series_id}") or {}
        # The API (behind a CDN cache) answers either {"series": ...} or {"data": {"series": ...}}.
        if isinstance(body.get("data"), dict):
            body = body["data"]
        info = body.get("series")
        if not info:
            raise SourceError(f"Series not found on Asura Scans: {series_id}")
        chapters = self._api(f"/series/{series_id}/chapters").get("data") or []
        return self.parse_series(series_id, info, chapters)

    def parse_series(self, series_id: str, info: dict[str, Any], raw_chapters: list[dict[str, Any]]) -> SeriesDetails:
        public = self._public_url(info)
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
                    published_at=_parse_date(ch.get("published_at") or ch.get("created_at")),
                    url=f"{public}/chapter/{num}",
                    locked=is_locked(ch),
                    free_at=free_at(ch),
                )
            )
        chapters.sort(key=lambda c: c.number)

        alt = info.get("alt_titles")
        if not alt:
            alt = [a.strip() for a in re.split(r"[•,]", info.get("alternative_titles") or "") if a.strip()]
        genres = [g["name"] for g in info.get("genres") or [] if isinstance(g, dict) and g.get("name")]
        if info.get("type"):
            genres.insert(0, str(info["type"]).capitalize())

        def people(v: Any) -> list[str]:
            return [p.strip() for p in re.split(r"[,;]", str(v)) if p.strip() and p.strip() != "_"] if v else []

        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=info["title"],
            url=public,
            cover_url=info.get("cover") or info.get("cover_url"),
            description=html_to_text(info.get("description")),
            authors=people(info.get("author")),
            artists=people(info.get("artist")),
            genres=genres,
            alt_titles=list(alt),
            status=SeriesStatus.parse(info.get("status")),
            chapters=chapters,
        )

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        if chapter.locked:
            raise SourceError(f"Chapter {chapter.number_str} is premium/early access and cannot be downloaded")
        body = self._api(f"/series/{chapter.series_id}/chapters/{chapter.chapter_id}")
        data = body.get("data") or {}
        if data.get("is_locked"):
            raise SourceError(f"Chapter {chapter.number_str} is locked on Asura Scans")
        pages = self.parse_pages((data.get("chapter") or {}).get("pages") or [])
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str}")
        return pages

    def parse_pages(self, raw: list[dict[str, Any]]) -> list[PageInfo]:
        headers = {"Referer": f"{self.base_url}/"}
        pages = []
        for i, p in enumerate(raw):
            tiles = None
            if p.get("tiles"):
                tiles = TileLayout(cols=p.get("tile_cols") or 4, rows=p.get("tile_rows") or 5, order=list(p["tiles"]))
            pages.append(PageInfo(index=i, url=p["url"], headers=headers, tiles=tiles))
        return pages

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """``/series?order=update``: series with a chapter since ``since`` (the feed has no chapter numbers)."""
        out: list[LatestUpdate] = []
        for page in range(max_pages):
            body = self._api("/series", offset=page * PER_PAGE, limit=PER_PAGE, order="update") or {}
            items = body.get("data") or []
            found, done = self.parse_latest(items, since)
            out.extend(found)
            if done or len(items) < PER_PAGE:
                break
        return out

    def parse_latest(self, items: list[dict[str, Any]], since: datetime) -> tuple[list[LatestUpdate], bool]:
        """(series with a new chapter, reached series not touched since ``since``)."""
        out: list[LatestUpdate] = []
        done = False
        for item in items:
            touched = _parse_date(item.get("updated_at"))
            if touched is not None and touched < since:
                done = True  # sorted by this date: nothing newer follows
                break
            last = _parse_date(item.get("last_chapter_at"))
            if last is None or last < since or not item.get("slug"):
                continue  # changed for another reason (cover, description ...)
            kind = (item.get("type") or "").lower() or None
            out.append(LatestUpdate(
                source=self.key, series_id=item["slug"], title=item.get("title") or item["slug"], updated_at=last,
                alt_titles=[t for t in item.get("alt_titles") or [] if isinstance(t, str)],
                url=self._public_url(item), cover_url=item.get("cover"),
                kind=kind if kind in ("manga", "manhwa", "manhua") else None))
        return out, done

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        host = urllib.parse.urlparse(self.base_url).hostname
        if parsed.hostname not in (host, f"www.{host}"):
            return None
        parts = parsed.path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] in ("comics", "series", "manga"):
            return strip_suffix(parts[1])
        return None
