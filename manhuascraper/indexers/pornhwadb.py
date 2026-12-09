"""PornhwaDB (pornhwadb.com) as a metadata indexer for 18+ manhwa.

A community database of adult Korean manhwa with a documented REST API
(https://pornhwadb.com/docs, version 1). It needs the user's own API key,
sent in the ``X-API-Key`` header; a key with the default ``catalogue:read``
permission is enough.

* ``GET /pornhwa?search=&limit=&fields=``: search by title or other titles.
* ``GET /pornhwa/<id>``: one series, by its numeric id (a slug works too).

It knows the title, other titles, synopsis, cover, authors and artists,
genres, status, the first year, a reader rating and the latest chapter
number. Like MangaUpdates it has no chapter list: its "chapters" are the
scenes readers tagged, not every chapter.

Their rules for the API (https://pornhwadb.com/docs#guide/api-policy), which
this module keeps to: personal, non-commercial use; 100 requests a minute per
key; no copying of the whole catalogue (only the series someone searches for
or has in the library are asked for); and credit with a link wherever the
data is shown (the series page links to the PornhwaDB entry).
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from .. import __version__
from ..sources.base import SeriesStatus, SourceError
from .base import Indexer, IndexerSeries, IndexerSummary

#: The fields asked for, so answers stay small (their docs ask for this).
SEARCH_FIELDS = "id,title,slug,coverImage,status,description,releaseYear,totalChapters"
DETAIL_FIELDS = ("id,title,slug,coverImage,status,description,artists,authors,creators,releaseYear,genreTags,"
                 "alternativeTitles,averageRating,totalRatings,totalChapters")
#: A search also finds series by their other titles, but only the series page
#: lists them: it is read for at most this many hits whose title does not match.
ALT_TITLE_LOOKUPS = 3

_KEY_ERRORS = {
    "MISSING_API_KEY": "PornhwaDB needs an API key. Add yours in Settings.",
    "INVALID_API_KEY": "PornhwaDB does not know this API key. Check it in Settings.",
    "INVALID_KEY_FORMAT": "This is not a PornhwaDB API key: it starts with pwdb_ and has at least 40 characters.",
    "REVOKED_API_KEY": "This PornhwaDB API key was revoked. Create a new one and put it in Settings.",
    "ACCOUNT_SUSPENDED": "The PornhwaDB account of this API key is suspended.",
    "API_KEY_DISABLED": "PornhwaDB has switched this API key off.",
    "INSUFFICIENT_SCOPE": "This PornhwaDB API key may not read the catalogue: it needs the catalogue:read permission.",
}


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _names(values: Any) -> list[str]:
    return [v.strip() for v in values or [] if isinstance(v, str) and v.strip()]


class PornhwaDB(Indexer):
    key = "pornhwadb"
    name = "PornhwaDB"
    base_url = "https://pornhwadb.com"
    api_url = "https://pornhwadb.com/api/v1"
    #: 100 requests a minute are allowed; stay a little under it.
    rate_limit = 1.5
    needs_key = True
    key_url = "https://pornhwadb.com/profile?tab=settings&section=developer"
    adult_only = True

    def __init__(self, http=None) -> None:
        super().__init__(http)
        session = getattr(self.http, "session", None)
        if session is not None:
            session.headers["User-Agent"] = f"ManhuaScraper/{__version__}"

    # ------------------------------------------------------------ requests

    def _json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self.api_key:
            raise SourceError(_KEY_ERRORS["MISSING_API_KEY"])
        resp = self.http.request("GET", f"{self.api_url}{path}", params=params or None, check=False,
                                 headers={"Accept": "application/json", "X-API-Key": self.api_key})
        try:
            data = resp.json()
        except Exception as exc:
            raise SourceError(f"PornhwaDB answered with something that is not JSON (HTTP {resp.status_code})") from exc
        if resp.status_code >= 400 or not isinstance(data, dict) or "data" not in data:
            code = data.get("code") if isinstance(data, dict) else None
            if code == "VALIDATION_ERROR" and params and "fields" in params:
                # A field this module asks for is gone: take the full answer instead.
                return self._json(path, {k: v for k, v in params.items() if k != "fields"})
            if code == "NOT_FOUND":
                raise SourceError("PornhwaDB does not list this series")
            if code == "RATE_LIMITED":
                raise SourceError("PornhwaDB's request limit for this API key is used up. Try again in a minute.")
            message = _KEY_ERRORS.get(code or "") or (data.get("error") if isinstance(data, dict) else None)
            raise SourceError(message or f"PornhwaDB answered HTTP {resp.status_code}")
        return data["data"]

    def check_key(self) -> str:
        """Ask for one series with the key. Returns a line for the user, or raises :class:`SourceError`."""
        self._json("/pornhwa", {"limit": 1, "fields": "id"})
        return "PornhwaDB accepted the key."

    # ------------------------------------------------------------ parsing

    def _url(self, rec: dict[str, Any]) -> str:
        slug = rec.get("slug")
        return f"{self.base_url}/pornhwa/{rec['id']}" + (f"/{urllib.parse.quote(str(slug))}" if slug else "")

    @staticmethod
    def _latest(rec: dict[str, Any]) -> float | None:
        try:
            n = float(rec.get("totalChapters") or 0)
        except (TypeError, ValueError):
            return None
        return n or None

    def parse_summary(self, rec: dict[str, Any]) -> IndexerSummary:
        return IndexerSummary(
            indexer=self.key,
            indexer_id=str(rec["id"]),
            title=(rec.get("title") or "").strip() or str(rec["id"]),
            cover_url=rec.get("coverImage") or None,
            url=self._url(rec),
            year=str(rec["releaseYear"]) if rec.get("releaseYear") else None,
            type="Manhwa",
            latest_chapter=self._latest(rec),
            alt_titles=_names(rec.get("alternativeTitles")),
            description=(rec.get("description") or "").strip() or None,
            adult=True,
        )

    def parse_series(self, rec: dict[str, Any]) -> IndexerSeries:
        if not isinstance(rec, dict) or "id" not in rec:
            raise SourceError("PornhwaDB did not return a series")
        title = (rec.get("title") or "").strip() or str(rec["id"])
        creators = [c for c in rec.get("creators") or [] if isinstance(c, dict) and (c.get("canonicalName") or "").strip()]
        authors = [c["canonicalName"].strip() for c in creators if c.get("role") == "author"]
        artists = [c["canonicalName"].strip() for c in creators if c.get("role") == "artist"]
        try:
            rating = float(rec.get("averageRating") or 0) if (rec.get("totalRatings") or 0) > 0 else 0.0
        except (TypeError, ValueError):
            rating = 0.0
        return IndexerSeries(
            indexer=self.key,
            indexer_id=str(rec["id"]),
            title=title,
            url=self._url(rec),
            cover_url=rec.get("coverImage") or None,
            description=(rec.get("description") or "").strip() or None,
            # The plain name lists are the older form of the same credits.
            authors=list(dict.fromkeys(authors or _names(rec.get("authors")))),
            artists=list(dict.fromkeys(artists or _names(rec.get("artists")))),
            genres=list(dict.fromkeys(_names(rec.get("genreTags")))),
            alt_titles=[a for a in dict.fromkeys(_names(rec.get("alternativeTitles"))) if a != title],
            status=SeriesStatus.parse(rec.get("status")),
            type="Manhwa",
            year=str(rec["releaseYear"]) if rec.get("releaseYear") else None,
            latest_chapter=self._latest(rec),
            adult=True,
            # Readers rate from 0.5 to 5 there; ManhuaScraper shows ratings out of 10.
            rating=round(rating * 2, 2) if rating else None,
        )

    # ------------------------------------------------------------ lookups

    def search(self, query: str) -> list[IndexerSummary]:
        query = " ".join(query.split())[:200]
        if not query:
            return []
        rows = self._json("/pornhwa", {"search": query, "limit": 25, "fields": SEARCH_FIELDS})
        out = [self.parse_summary(r) for r in rows or [] if isinstance(r, dict) and r.get("id")]
        want, looked = _norm(query), 0
        for summary in out:
            if looked >= ALT_TITLE_LOOKUPS:
                break
            if want and want in _norm(summary.title):
                continue
            # Found by another title: read which ones it has, so it can be matched by name.
            looked += 1
            try:
                rec = self._json(f"/pornhwa/{summary.indexer_id}", {"fields": "id,alternativeTitles"})
            except SourceError:
                continue
            if not isinstance(rec, dict):
                continue
            summary.alt_titles = [a for a in _names(rec.get("alternativeTitles")) if a != summary.title]
        return out

    def get_series(self, indexer_id: str) -> IndexerSeries:
        ref = str(indexer_id).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]*", ref):
            raise SourceError(f"Not a PornhwaDB series id: {indexer_id}")
        return self.parse_series(self._json(f"/pornhwa/{ref}", {"fields": DETAIL_FIELDS}))

    def id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if (parsed.hostname or "").lower() not in ("pornhwadb.com", "www.pornhwadb.com"):
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "pornhwa":
            # /pornhwa/<id>/<slug>; older links are /pornhwa/<slug>, which the API takes as well.
            return parts[1] if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]*", parts[1]) else None
        return None
