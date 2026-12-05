"""MangaUpdates (Baka-Updates) as the metadata indexer.

Public JSON API, no key needed: https://api.mangaupdates.com/

* ``POST /v1/series/search``  ``{"search": "...", "perpage": 25}``
* ``GET  /v1/series/<id>``

MangaUpdates covers manhua and manhwa far better than the other free
databases, lists many alternative titles (useful to find a series on the
download sites) and tracks the latest chapter number. It does not list the
chapters one by one; ManhuaScraper builds that list from the sites.
"""

from __future__ import annotations

import html
import re
import urllib.parse
from typing import Any

from ..adult import adult_genres
from ..sources.base import SeriesStatus, SourceError
from .base import Indexer, IndexerSeries, IndexerSummary

_LINK = re.compile(r"\[([^\]]*)\]\((?:[^)]*)\)")


def clean_text(value: str | None) -> str | None:
    """MangaUpdates descriptions are Markdown-ish with some HTML; make them plain text."""
    if not value:
        return None
    text = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = _LINK.sub(r"\1", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return html.unescape(text).strip() or None


def parse_status(text: str | None, completed: bool | None) -> SeriesStatus:
    t = (text or "").lower()
    if completed:
        return SeriesStatus.COMPLETED
    # "Season 1 complete, on hiatus": the hiatus is what matters now.
    if "hiatus" in t:
        return SeriesStatus.HIATUS
    if "complete" in t:
        return SeriesStatus.COMPLETED
    if any(w in t for w in ("cancel", "dropped", "discontinued", "axed")):
        return SeriesStatus.CANCELLED
    if "ongoing" in t:
        return SeriesStatus.ONGOING
    return SeriesStatus.ONGOING if completed is False and t else SeriesStatus.UNKNOWN


def _image(rec: dict[str, Any]) -> str | None:
    url = (rec.get("image") or {}).get("url") or {}
    return url.get("original") or url.get("thumb")


def _latest(rec: dict[str, Any]) -> float | None:
    try:
        n = float(rec.get("latest_chapter") or 0)
    except (TypeError, ValueError):
        return None
    return n or None


#: Categories (MangaUpdates' tags) kept per series, best voted first.
MAX_TAGS = 25


def parse_tags(categories: list[dict[str, Any]] | None) -> list[str]:
    """Categories voted up by readers, best first. Without votes, the first few as listed."""
    cats = [c for c in categories or [] if c.get("category")]
    voted = sorted((c for c in cats if (c.get("votes") or 0) > 0), key=lambda c: -(c.get("votes") or 0))
    picked = voted or cats[:10]
    return list(dict.fromkeys(clean_text(c["category"]) for c in picked if clean_text(c["category"])))[:MAX_TAGS]


def _rating(rec: dict[str, Any]) -> float | None:
    try:
        r = float(rec.get("bayesian_rating") or 0)
    except (TypeError, ValueError):
        return None
    return round(r, 2) if r and (rec.get("rating_votes") or 0) > 0 else None


class MangaUpdates(Indexer):
    key = "mangaupdates"
    name = "MangaUpdates"
    base_url = "https://www.mangaupdates.com"
    api_url = "https://api.mangaupdates.com/v1"
    rate_limit = 1.0

    def _json(self, method: str, path: str, **kw: Any) -> Any:
        resp = self.http.request(method, f"{self.api_url}{path}", headers={"Accept": "application/json"}, **kw)
        try:
            return resp.json()
        except Exception as exc:
            raise SourceError(f"MangaUpdates answered with something that is not JSON: {exc}") from exc

    def search(self, query: str) -> list[IndexerSummary]:
        data = self._json("POST", "/series/search", json={"search": query, "perpage": 25})
        out = []
        for r in data.get("results") or []:
            if not r.get("record"):
                continue
            summary = self.parse_summary(r["record"])
            hit = clean_text(r.get("hit_title"))
            if hit and hit != summary.title:
                summary.alt_titles.append(hit)  # the alternative title that matched
            out.append(summary)
        return out

    def parse_summary(self, rec: dict[str, Any]) -> IndexerSummary:
        return IndexerSummary(
            indexer=self.key,
            indexer_id=str(rec["series_id"]),
            title=clean_text(rec.get("title")) or str(rec["series_id"]),
            cover_url=_image(rec),
            url=rec.get("url"),
            year=rec.get("year") or None,
            type=rec.get("type") or None,
            latest_chapter=_latest(rec),
            alt_titles=[a["title"] for a in rec.get("associated") or [] if a.get("title")],
            description=clean_text(rec.get("description")),
            adult=adult_genres(g.get("genre") for g in rec.get("genres") or []),
        )

    def get_series(self, indexer_id: str) -> IndexerSeries:
        if not str(indexer_id).isdigit():
            raise SourceError(f"Not a MangaUpdates series id: {indexer_id}")
        return self.parse_series(self._json("GET", f"/series/{indexer_id}"))

    def parse_series(self, rec: dict[str, Any]) -> IndexerSeries:
        if "series_id" not in rec:
            raise SourceError(rec.get("reason") or "MangaUpdates did not return a series")
        authors = [a["name"] for a in rec.get("authors") or [] if a.get("type") == "Author" and a.get("name")]
        artists = [a["name"] for a in rec.get("authors") or [] if a.get("type") == "Artist" and a.get("name")]
        title = clean_text(rec.get("title")) or str(rec["series_id"])
        alts = [clean_text(a.get("title")) for a in rec.get("associated") or []]
        return IndexerSeries(
            indexer=self.key,
            indexer_id=str(rec["series_id"]),
            title=title,
            url=rec.get("url"),
            cover_url=_image(rec),
            description=clean_text(rec.get("description")),
            authors=list(dict.fromkeys(authors)),
            artists=list(dict.fromkeys(artists)),
            genres=[g["genre"] for g in rec.get("genres") or [] if g.get("genre")],
            alt_titles=[a for a in dict.fromkeys(alts) if a and a != title],
            status=parse_status(rec.get("status"), rec.get("completed")),
            type=rec.get("type") or None,
            year=rec.get("year") or None,
            latest_chapter=_latest(rec),
            adult=adult_genres(g.get("genre") for g in rec.get("genres") or []),
            tags=parse_tags(rec.get("categories")),
            rating=_rating(rec),
            publishers=[{"name": p["publisher_name"], "type": p.get("type") or None}
                        for p in rec.get("publishers") or [] if p.get("publisher_name")],
            related=[{"relation": r.get("relation_type") or "Related", "indexer_id": str(r["related_series_id"]),
                      "title": clean_text(r.get("related_series_name")), "url": r.get("related_series_url")}
                     for r in rec.get("related_series") or [] if r.get("related_series_id")],
        )

    def id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if not (parsed.hostname or "").endswith("mangaupdates.com"):
            return None
        parts = parsed.path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] == "series" and re.fullmatch(r"[0-9a-z]+", parts[1]):
            # New-style links carry the id in base 36: /series/6z1uqw7/solo-leveling
            return str(int(parts[1], 36))
        return None
