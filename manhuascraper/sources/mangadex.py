"""MangaDex (mangadex.org) as a download site, through its public API.

Docs: https://api.mangadex.org/docs/ . No account or key is needed.

* Search: ``GET /manga?title=&availableTranslatedLanguage[]=en``.
* Series: ``GET /manga/<uuid>`` for metadata (parsed by the MangaDex indexer,
  so both read it the same way), and ``GET /manga/<uuid>/feed`` for the
  English chapters, 500 at a time.
* Pages: ``GET /at-home/server/<chapter uuid>`` names a MangaDex@Home image
  server and the chapter's files: ``<baseUrl>/data/<hash>/<file>``. That
  address is only good for about 15 minutes, which is why pages are looked
  up right before a chapter downloads.

Only chapters hosted on MangaDex are listed: chapters that just link to an
official site (``externalUrl``), chapters taken down (``isUnavailable``),
chapters with no pages and chapters scheduled for later are all left out.
When several groups translated the same chapter, the first upload is kept,
so the chapter id stays the same between checks.

MangaDex sends browser-looking clients to a bot challenge; API clients must
say who they are in the User-Agent instead. The at-home endpoint allows 40
requests a minute, hence the low request rate.
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any

from .. import __version__
from . import register
from .base import ChapterInfo, LatestUpdate, PageInfo, SeriesDetails, SeriesSummary, Source, SourceError
from .http import HttpClient, HttpError

API_URL = "https://api.mangadex.org"
SITE_URL = "https://mangadex.org"
PER_PAGE = 20
FEED_PAGE = 500
#: The API refuses offset + limit above 10,000.
_FEED_MAX = 10_000
_RATINGS = ["safe", "suggestive", "erotica"]
#: Chapters per request when reading the latest uploads.
_LATEST_PAGE = 100
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _identify(client: HttpClient) -> None:
    session = getattr(client, "session", None)
    if session is not None:
        session.headers["User-Agent"] = f"ManhuaScraper/{__version__}"


@register
class MangaDex(Source):
    key = "mangadex"
    name = "MangaDex"
    base_url = SITE_URL
    lang = "en"
    rate_limit = 0.6
    download_chapters = 2
    download_pages = 4
    image_rate_limit = 6.0

    def __init__(self, http=None) -> None:
        super().__init__(http)
        _identify(self.http)
        # Metadata is read exactly like the MangaDex indexer reads it.
        from ..indexers.mangadex import MangaDex as MangaDexIndexer
        self._meta = MangaDexIndexer(http=self.http)

    @property
    def image_http(self):
        client = super().image_http
        if client is not self.http and not getattr(client, "_mangadex_ua", False):
            _identify(client)
            client._mangadex_ua = True
        return client

    def _json(self, path: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        resp = self.http.get(f"{API_URL}{path}", params=params or None, headers={"Accept": "application/json"})
        try:
            data = resp.json()
        except Exception as exc:
            raise SourceError(f"MangaDex answered with something that is not JSON: {exc}") from exc
        if not isinstance(data, dict) or data.get("result") != "ok":
            errors = (data or {}).get("errors") if isinstance(data, dict) else None
            raise SourceError((errors or [{}])[0].get("detail") or "MangaDex did not answer as expected")
        return data

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        params = [("limit", str(PER_PAGE)), ("offset", str((max(page, 1) - 1) * PER_PAGE)),
                  ("includes[]", "cover_art"), ("availableTranslatedLanguage[]", "en"),
                  *[("contentRating[]", r) for r in ([*_RATINGS, "pornographic"] if self.include_adult else _RATINGS)]]
        if query.strip():
            params += [("title", query.strip()), ("order[relevance]", "desc")]
        else:
            params.append(("order[followedCount]", "desc"))
        results = []
        for m in self._json("/manga", params).get("data") or []:
            s = self._meta.parse_summary(m)
            results.append(SeriesSummary(self.key, s.indexer_id, s.title, s.cover_url, s.url))
        return results

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        if not _UUID.fullmatch(str(series_id)):
            raise SourceError(f"Not a MangaDex series id: {series_id}")
        try:
            meta = self._meta.get_series(series_id)
        except HttpError as exc:
            if exc.status != 404:
                raise
            raise SourceError(f"Series not found on MangaDex: {series_id}") from exc
        except SourceError as exc:
            raise SourceError(f"Series not found on MangaDex: {series_id} ({exc})") from exc
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=meta.title,
            url=meta.url,
            cover_url=meta.cover_url,
            description=meta.description,
            authors=meta.authors,
            artists=meta.artists,
            genres=meta.genres,
            alt_titles=meta.alt_titles,
            status=meta.status,
            adult=meta.adult,
            chapters=self.parse_chapters(series_id, self._feed(series_id)),
        )

    def _feed(self, series_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        offset = 0
        while offset + FEED_PAGE <= _FEED_MAX:
            params = [("translatedLanguage[]", "en"), ("limit", str(FEED_PAGE)), ("offset", str(offset)),
                      ("order[chapter]", "asc"), ("order[createdAt]", "asc"),
                      ("includeExternalUrl", "0"), ("includeFuturePublishAt", "0"),
                      ("includeUnavailable", "0"), ("includeEmptyPages", "0"),
                      *[("contentRating[]", r) for r in [*_RATINGS, "pornographic"]]]
            body = self._json(f"/manga/{series_id}/feed", params)
            batch = body.get("data") or []
            items.extend(batch)
            offset += FEED_PAGE
            if not batch or offset >= int(body.get("total") or 0):
                break
        return items

    def parse_chapters(self, series_id: str, items: list[dict[str, Any]]) -> list[ChapterInfo]:
        def uploaded(item: dict[str, Any]) -> datetime:
            return _date((item.get("attributes") or {}).get("createdAt")) or _EPOCH

        by_number: dict[float, ChapterInfo] = {}
        oneshots: list[dict[str, Any]] = []
        for item in sorted(items, key=uploaded):
            a = item.get("attributes") or {}
            if a.get("externalUrl") or a.get("isUnavailable") or not (a.get("pages") or 0) \
                    or (a.get("translatedLanguage") or "en") != "en":
                continue
            number = _float(a.get("chapter"))
            if number is None:
                oneshots.append(item)
                continue
            if number in by_number:
                continue
            by_number[number] = self._chapter(series_id, item, number)
        if not by_number and oneshots:
            # A oneshot has no chapter number: call it chapter 1.
            by_number[1.0] = self._chapter(series_id, oneshots[0], 1.0)
        return sorted(by_number.values(), key=lambda c: c.number)

    def _chapter(self, series_id: str, item: dict[str, Any], number: float) -> ChapterInfo:
        a = item.get("attributes") or {}
        return ChapterInfo(
            source=self.key,
            series_id=series_id,
            chapter_id=item["id"],
            number=number,
            title=(a.get("title") or "").strip() or None,
            published_at=_date(a.get("readableAt") or a.get("publishAt") or a.get("createdAt")),
            url=f"{SITE_URL}/chapter/{item['id']}",
        )

    # -- pages -------------------------------------------------------------

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        # A pasted chapter link names one group's upload: use that one.
        m = re.search(r"/chapter/(" + _UUID.pattern + ")", chapter.url or "", re.I)
        chapter_id = m.group(1).lower() if m else chapter.chapter_id
        if not _UUID.fullmatch(chapter_id):
            raise SourceError(f"Not a MangaDex chapter id: {chapter_id}")
        body = self._json(f"/at-home/server/{chapter_id}")
        pages = self.parse_pages(body)
        if not pages:
            raise SourceError(f"No pages for chapter {chapter.number_str} on MangaDex")
        return pages

    @staticmethod
    def parse_pages(body: dict[str, Any]) -> list[PageInfo]:
        base = (body.get("baseUrl") or "").rstrip("/")
        ch = body.get("chapter") or {}
        files, digest = ch.get("data") or [], ch.get("hash")
        if not base or not digest:
            return []
        return [PageInfo(index=i, url=f"{base}/data/{digest}/{name}") for i, name in enumerate(files)]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """English chapters uploaded since ``since`` (``/chapter``), grouped by series."""
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        ratings = [*_RATINGS, "pornographic"] if self.include_adult else _RATINGS
        items: list[dict[str, Any]] = []
        for page in range(max_pages):
            offset = page * _LATEST_PAGE
            if offset + _LATEST_PAGE > _FEED_MAX:
                break
            body = self._json("/chapter", [
                ("translatedLanguage[]", "en"), ("createdAtSince", stamp), ("order[createdAt]", "desc"),
                ("limit", str(_LATEST_PAGE)), ("offset", str(offset)), ("includes[]", "manga"),
                ("includeExternalUrl", "0"), *[("contentRating[]", r) for r in ratings]])
            items.extend(body.get("data") or [])
            if offset + _LATEST_PAGE >= int(body.get("total") or 0):
                break
        return self.parse_latest(items)

    def parse_latest(self, items: list[dict[str, Any]], now: datetime | None = None) -> list[LatestUpdate]:
        now = now or datetime.now(timezone.utc)
        out: dict[str, LatestUpdate] = {}
        for item in items:
            a = item.get("attributes") or {}
            number = _float(a.get("chapter"))
            published = _date(a.get("readableAt")) or _date(a.get("publishAt")) or _date(a.get("createdAt"))
            future = _date(a.get("publishAt"))
            if number is None or a.get("externalUrl") or (future is not None and future > now):
                continue  # announcements, links to other sites, chapters not out yet
            manga = next((r for r in item.get("relationships") or [] if r.get("type") == "manga"), None)
            if not manga or not manga.get("id"):
                continue
            m = manga.get("attributes") or {}
            up = out.get(manga["id"])
            if up is None:
                titles = m.get("title") or {}
                title = titles.get("en") or next(iter(titles.values()), None)
                alts = [v for t in m.get("altTitles") or [] for v in t.values() if isinstance(v, str)]
                if not title:
                    continue
                links = m.get("links") or {}
                ids = {"mangadex": manga["id"]}
                if links.get("mu"):
                    ids["mangaupdates"] = str(links["mu"])
                up = out[manga["id"]] = LatestUpdate(
                    source=self.key, series_id=manga["id"], title=title, alt_titles=alts,
                    url=f"https://mangadex.org/title/{manga['id']}", adult=m.get("contentRating") in ("erotica", "pornographic"),
                    kind={"ja": "manga", "ko": "manhwa", "zh": "manhua", "zh-hk": "manhua"}.get(m.get("originalLanguage") or ""),
                    ids=ids)
            if number not in up.numbers:
                up.numbers.append(number)
            if published and (up.updated_at is None or published > up.updated_at):
                up.updated_at = published
        for up in out.values():
            up.numbers.sort()
        return list(out.values())

    def series_id_from_url(self, url: str) -> str | None:
        return self._meta.id_from_url(url)

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        series_id = self.series_id_from_url(url)
        if series_id:
            return None  # a series link, not a chapter
        parsed = urllib.parse.urlparse(url)
        if not (parsed.hostname or "").endswith("mangadex.org"):
            return None
        m = re.match(r"/chapter/(" + _UUID.pattern + ")", parsed.path, re.I)
        if not m:
            return None
        try:
            data = self._json(f"/chapter/{m.group(1).lower()}")["data"]
        except Exception:
            return None
        number = _float((data.get("attributes") or {}).get("chapter"))
        manga = next((r["id"] for r in data.get("relationships") or [] if r.get("type") == "manga"), None)
        return (manga, number) if manga and number is not None else None
