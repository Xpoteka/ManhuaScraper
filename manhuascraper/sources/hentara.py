"""Hentara (hentara.com, also manhwaepisodes.com): 18+ manhwa in English, many uncensored.

The site is a single page app that reads plain JSON files from its CDN, so we
read the same files:

* ``cdn.hentara.com/data/index.json``: every series (``comics``: slug, title,
  thumbnail, episode count, views). Searching filters this list, which is
  fetched at most every half hour.
* ``/data/comics/<slug>.json``: one series and its ``episodes``
  (``episode_number``, ``created_at``).
* ``/data/episodes/<slug>/<number>.json``: the ``pages`` of one chapter.

The series id is the slug and the chapter id the episode number.
Everything on the site is 18+.
"""

from __future__ import annotations

import re
import threading
import time
import urllib.parse
from typing import Any

from . import register
from .base import (
    LatestUpdate,
    ChapterInfo,
    PageInfo,
    SeriesDetails,
    SeriesSummary,
    Source,
    SourceError,
)
from .common import parse_date
from .http import HttpError

BASE_URL = "https://hentara.com"
DATA_URL = "https://cdn.hentara.com/data"
_HOSTS = {"hentara.com", "www.hentara.com", "manhwaepisodes.com", "www.manhwaepisodes.com"}
INDEX_MAX_AGE = 30 * 60
PER_PAGE = 24


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _number_str(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


@register
class Hentara(Source):
    key = "hentara"
    name = "Hentara"
    base_url = BASE_URL
    adult = True
    rate_limit = 2.0
    download_chapters = 5
    download_pages = 6
    image_rate_limit = 20.0

    def __init__(self, http=None) -> None:
        super().__init__(http)
        self._index: list[dict[str, Any]] | None = None
        self._index_at = 0.0
        self._index_lock = threading.Lock()

    def _json(self, path: str) -> Any:
        resp = self.http.get(f"{DATA_URL}{path}", headers={"Accept": "application/json", "Referer": f"{BASE_URL}/",
                                                           "Origin": BASE_URL})
        try:
            return resp.json()
        except Exception as exc:
            raise SourceError(f"Hentara answered with something that is not JSON: {exc}") from exc

    def prune_cache(self) -> bool:
        """Drop the cached catalogue JSON once it expires so idle memory stays low."""
        with self._index_lock:
            if self._index is not None and time.monotonic() - self._index_at > INDEX_MAX_AGE:
                self._index = None
                return True
            return False

    def index(self) -> list[dict[str, Any]]:
        """Every series on the site (cached for half an hour)."""
        with self._index_lock:
            if self._index is None or time.monotonic() - self._index_at > INDEX_MAX_AGE:
                data = self._json("/index.json")
                comics = data.get("comics") if isinstance(data, dict) else None
                if not isinstance(comics, list):
                    raise SourceError("Hentara's series list could not be read")
                self._index, self._index_at = comics, time.monotonic()
            return self._index

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        comics = [c for c in self.index() if c.get("slug") and c.get("title")]
        words = _norm(query).split()
        if words:
            def score(c: dict[str, Any]) -> tuple:
                title = _norm(c["title"])
                return (title != " ".join(words), not title.startswith(" ".join(words)), -(c.get("view_count") or 0))

            hits = [c for c in comics if all(w in f'{_norm(c["title"])} {_norm(c["slug"])}' for w in words)]
            hits.sort(key=score)
        else:
            hits = sorted(comics, key=lambda c: -(c.get("view_count") or 0))
        start = (max(page, 1) - 1) * PER_PAGE
        return [SeriesSummary(self.key, c["slug"], c["title"].strip(), c.get("thumbnail_url"),
                              f"{BASE_URL}/manhwa/{c['slug']}") for c in hits[start:start + PER_PAGE]]

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        try:
            data = self._json(f"/comics/{urllib.parse.quote(series_id)}.json")
        except HttpError as exc:
            if exc.status == 404 or (exc.status == 403 and not exc.blocked):
                raise SourceError(f"Series not found on Hentara: {series_id}") from exc
            raise
        return self.parse_series(series_id, data)

    def parse_series(self, series_id: str, data: dict[str, Any]) -> SeriesDetails:
        comic = (data or {}).get("comic") if isinstance(data, dict) else None
        if not comic or not comic.get("title"):
            raise SourceError(f"Series not found on Hentara: {series_id}")
        genres = [g.get("name") if isinstance(g, dict) else g for g in comic.get("genres") or []]
        title = comic["title"].strip()
        alt = re.sub(r"\s*\(?uncensored\)?\s*$", "", title, flags=re.I).strip()
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=f"{BASE_URL}/manhwa/{series_id}",
            cover_url=comic.get("cover_url") or comic.get("thumbnail_url"),
            description=(comic.get("description") or "").strip() or None,
            genres=[g for g in genres if isinstance(g, str) and g.strip()],
            alt_titles=[alt] if alt and alt != title else [],
            chapters=self.parse_chapters(series_id, data.get("episodes") or []),
            adult=True,
        )

    def parse_chapters(self, series_id: str, episodes: list[dict[str, Any]]) -> list[ChapterInfo]:
        by_number: dict[float, ChapterInfo] = {}
        for ep in sorted(episodes, key=lambda e: e.get("created_at") or ""):
            try:
                number = float(ep.get("episode_number"))
            except (TypeError, ValueError):
                continue
            if number in by_number:
                continue
            ref = _number_str(number)
            by_number[number] = ChapterInfo(
                source=self.key, series_id=series_id, chapter_id=ref, number=number,
                title=(ep.get("title") or "").strip() or None, published_at=parse_date(ep.get("created_at")),
                url=f"{BASE_URL}/manhwa/{series_id}/chapter-{int(number):02d}" if number.is_integer() else None,
            )
        return sorted(by_number.values(), key=lambda c: c.number)

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        path = f"/episodes/{urllib.parse.quote(chapter.series_id)}/{urllib.parse.quote(chapter.chapter_id)}.json"
        try:
            data = self._json(path)
        except HttpError as exc:
            if exc.status == 404 or (exc.status == 403 and not exc.blocked):
                raise SourceError(f"Chapter {chapter.number_str} is gone from Hentara") from exc
            raise
        pages = self.parse_pages(data)
        if not pages:
            raise SourceError(f"No pages found for chapter {chapter.number_str} on Hentara")
        return pages

    @staticmethod
    def parse_pages(data: dict[str, Any]) -> list[PageInfo]:
        items = [p for p in (data or {}).get("pages") or [] if isinstance(p, dict) and p.get("image_url")]
        items.sort(key=lambda p: p.get("page_number") or 0)
        headers = {"Referer": f"{BASE_URL}/"}
        return [PageInfo(index=i, url=p["image_url"], headers=headers) for i, p in enumerate(items)]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """The series list carries each series' latest episode and its date."""
        return self.parse_latest(self.index(), since)

    def parse_latest(self, comics: list[dict[str, Any]], since: datetime) -> list[LatestUpdate]:
        out = []
        for c in comics:
            when = parse_date(c.get("latest_episode_date"))
            if not c.get("slug") or not c.get("title") or when is None or when < since:
                continue
            try:
                numbers = [float(c["latest_episode"])] if c.get("latest_episode") is not None else []
            except (TypeError, ValueError):
                numbers = []
            out.append(LatestUpdate(source=self.key, series_id=c["slug"], title=c["title"].strip(), numbers=numbers,
                                    updated_at=when, url=f"{BASE_URL}/manhwa/{c['slug']}",
                                    cover_url=c.get("thumbnail_url"), adult=True, kind="manhwa"))
        out.sort(key=lambda u: u.updated_at, reverse=True)
        return out

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in _HOSTS:
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "manhwa":
            return urllib.parse.unquote(parts[1])
        return None
