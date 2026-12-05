"""MangaDex as a second metadata indexer.

Public JSON API, no key needed: https://api.mangadex.org/docs/

* ``GET /manga?title=...&includes[]=cover_art``
* ``GET /manga/<uuid>?includes[]=cover_art&includes[]=author&includes[]=artist``

MangaUpdates stays the main indexer. MangaDex is the fallback for series that
MangaUpdates does not list, such as recent Western webtoons (Dungeon Crawler
Carl, for one). Its chapter counts are often empty, so ``latest_chapter`` is
only set when MangaDex knows it.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from .. import __version__
from ..adult import ADULT_RATINGS
from ..sources.base import SeriesStatus, SourceError
from .base import Indexer, IndexerSeries, IndexerSummary
from .mangaupdates import clean_text

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)

#: Original language -> the type names MangaUpdates uses.
_TYPES = {"ko": "Manhwa", "zh": "Manhua", "zh-hk": "Manhua", "ja": "Manga"}

_STATUS = {
    "ongoing": SeriesStatus.ONGOING,
    "completed": SeriesStatus.COMPLETED,
    "hiatus": SeriesStatus.HIATUS,
    "cancelled": SeriesStatus.CANCELLED,
}

_RATINGS = ["safe", "suggestive", "erotica"]


def _localized(values: dict[str, str] | None, *langs: str) -> str | None:
    """Pick the English text, else the first one there is."""
    values = values or {}
    for lang in (*langs, "en"):
        if values.get(lang):
            return values[lang]
    return next((v for v in values.values() if v), None)


def _number(value: Any) -> float | None:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return None
    return n or None


class MangaDex(Indexer):
    key = "mangadex"
    name = "MangaDex"
    base_url = "https://mangadex.org"
    api_url = "https://api.mangadex.org"
    covers_url = "https://uploads.mangadex.org/covers"
    rate_limit = 2.0
    proxied_image_hosts = ("uploads.mangadex.org",)

    def __init__(self, http=None) -> None:
        super().__init__(http)
        # MangaDex sends browser-looking clients to a bot challenge; API
        # clients must say who they are instead (covers included).
        session = getattr(self.http, "session", None)
        if session is not None:
            session.headers["User-Agent"] = f"ManhuaScraper/{__version__}"

    def _json(self, path: str, params: list[tuple[str, str]]) -> Any:
        resp = self.http.request("GET", f"{self.api_url}{path}", params=params,
                                 headers={"Accept": "application/json"})
        try:
            data = resp.json()
        except Exception as exc:
            raise SourceError(f"MangaDex answered with something that is not JSON: {exc}") from exc
        if data.get("result") != "ok":
            errors = data.get("errors") or [{}]
            raise SourceError(errors[0].get("detail") or "MangaDex did not return a series")
        return data

    # ------------------------------------------------------------ parsing

    def _cover(self, m: dict[str, Any]) -> str | None:
        for rel in m.get("relationships") or []:
            name = (rel.get("attributes") or {}).get("fileName")
            if rel.get("type") == "cover_art" and name:
                return f"{self.covers_url}/{m['id']}/{name}"
        return None

    def _titles(self, attrs: dict[str, Any]) -> tuple[str | None, list[str]]:
        title = _localized(attrs.get("title"))
        alts: list[str] = []
        # English and romanized names first: those are the ones sites use.
        alt_maps = attrs.get("altTitles") or []
        for want in (("en",), ("ko-ro", "ja-ro", "zh-ro"), None):
            for alt in alt_maps:
                for lang, text in alt.items():
                    if text and (want is None or lang in want):
                        alts.append(text)
        return title, [a for a in dict.fromkeys(alts) if a != title]

    def parse_summary(self, m: dict[str, Any]) -> IndexerSummary:
        attrs = m.get("attributes") or {}
        title, alts = self._titles(attrs)
        return IndexerSummary(
            indexer=self.key,
            indexer_id=m["id"],
            title=title or m["id"],
            cover_url=self._cover(m),
            url=f"{self.base_url}/title/{m['id']}",
            year=str(attrs["year"]) if attrs.get("year") else None,
            type=_TYPES.get(attrs.get("originalLanguage") or "", "Comic"),
            latest_chapter=_number(attrs.get("lastChapter")),
            alt_titles=alts,
            description=clean_text(_localized(attrs.get("description"))),
            adult=attrs.get("contentRating") in ADULT_RATINGS,
        )

    def parse_series(self, m: dict[str, Any]) -> IndexerSeries:
        s = self.parse_summary(m)
        attrs = m.get("attributes") or {}
        people = {"author": [], "artist": []}
        for rel in m.get("relationships") or []:
            name = (rel.get("attributes") or {}).get("name")
            if rel.get("type") in people and name:
                people[rel["type"]].append(name)
        genres = [_localized((t.get("attributes") or {}).get("name")) for t in attrs.get("tags") or []
                  if (t.get("attributes") or {}).get("group") in ("genre", "theme")]
        # Themes, formats ("Long Strip", "Full Color") and content warnings as tags.
        tags = [_localized((t.get("attributes") or {}).get("name")) for t in attrs.get("tags") or []
                if (t.get("attributes") or {}).get("group") in ("theme", "format", "content")]
        related = [{"relation": (r.get("related") or "related").replace("_", " ").capitalize(),
                    "indexer_id": r["id"], "title": None, "url": f"{self.base_url}/title/{r['id']}"}
                   for r in m.get("relationships") or [] if r.get("type") == "manga" and r.get("id")]
        return IndexerSeries(
            indexer=self.key,
            indexer_id=s.indexer_id,
            title=s.title,
            url=s.url,
            cover_url=s.cover_url,
            description=s.description,
            authors=list(dict.fromkeys(people["author"])),
            artists=list(dict.fromkeys(people["artist"])),
            genres=[g for g in genres if g],
            alt_titles=s.alt_titles,
            status=_STATUS.get(attrs.get("status") or "", SeriesStatus.UNKNOWN),
            type=s.type,
            year=s.year,
            latest_chapter=s.latest_chapter,
            adult=s.adult,
            tags=[t for t in dict.fromkeys(tags) if t],
            related=related,
        )

    # ------------------------------------------------------------ API

    def ratings(self) -> list[str]:
        """Content ratings to search. MangaDex leaves out "pornographic" unless asked."""
        return [*_RATINGS, "pornographic"] if self.include_adult else _RATINGS

    def search(self, query: str) -> list[IndexerSummary]:
        params = [("title", query), ("limit", "25"), ("includes[]", "cover_art"),
                  ("order[relevance]", "desc"), *[("contentRating[]", r) for r in self.ratings()]]
        return [self.parse_summary(m) for m in self._json("/manga", params).get("data") or []]

    def get_series(self, indexer_id: str) -> IndexerSeries:
        if not _UUID.fullmatch(str(indexer_id)):
            raise SourceError(f"Not a MangaDex series id: {indexer_id}")
        params = [("includes[]", "cover_art"), ("includes[]", "author"), ("includes[]", "artist")]
        return self.parse_series(self._json(f"/manga/{indexer_id}", params)["data"])

    def id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if not (parsed.hostname or "").endswith("mangadex.org"):
            return None
        m = re.match(r"/(?:title|manga)/(" + _UUID.pattern + ")", parsed.path, re.I)
        return m.group(1).lower() if m else None
