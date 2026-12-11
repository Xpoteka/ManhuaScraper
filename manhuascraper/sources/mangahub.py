"""MangaHub (mangahub.io).

The site is backed by a GraphQL API at ``/graphql``. Every request needs an
access key, sent both as the ``mhub_access`` cookie and the
``x-mhub-access`` header. A random key works until it is rate limited; a
fresh one is handed out as a cookie when a chapter page is opened.
Page lists can be encrypted with AES-GCM; the keys come from
``/api/chapter-crypto``.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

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

CDN_URL = "https://imgx.mghcdn.com"
THUMB_URL = "https://thumb.mghcdn.com"

#: The updates page (4.4.0): one ``media-manga`` block per series.
_UPDATE_ITEM = re.compile(r'<div class="media-manga media">.*?</p></div></div>', re.S)
_UPDATE_SERIES = re.compile(r'<h4 class="media-heading">.*?<a href="[^"]*/manga/([^"/?#]+)"[^>]*>(.*?)</a>', re.S)
_UPDATE_CHAPTER = re.compile(r'href="[^"]*/chapter/([^"/?#]+)/chapter-(\d+(?:\.\d+)?)"')
_UPDATE_IMG = re.compile(r'<img[^>]+src="([^"]+)"')


def _html_text(value: str) -> str:
    import html as _html

    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


_API_ERROR = re.compile(r"rate\s*limit|api\s*key\s*(?:invalid)?|encryption(?:\s*error)?", re.I)


def _gql_str(value: str) -> str:
    """Quote a string for inlining into a GraphQL query."""
    return json.dumps(value)


def _b64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def decrypt_pages(payload: str, crypto: dict[str, Any]) -> str:
    """Decrypt an ``enc:v1:<keyId>:<iv>:<tag>:<ciphertext>`` page list."""
    parts = payload.split(":")
    if len(parts) < 6:
        raise SourceError("Malformed encrypted page list")
    key_id, iv, tag, ct = parts[2], parts[3], parts[4], parts[5]
    key = (crypto.get("keys") or {}).get(key_id)
    if key is None and (crypto.get("keyId") in (None, key_id)):
        key = crypto.get("key")
    if not key:
        raise SourceError(f"No decryption key for keyId {key_id}")
    plain = AESGCM(_b64url(key)).decrypt(_b64url(iv), _b64url(ct) + _b64url(tag), None)
    return plain.decode()


def parse_page_list(pages_json: str) -> list[str]:
    data = json.loads(pages_json)
    if isinstance(data, dict) and "i" in data:
        prefix = data.get("p", "")
        paths = [f"{prefix}{p}" for p in data["i"]]
    elif isinstance(data, list):
        paths = [str(p) for p in data]
    elif isinstance(data, dict):
        paths = [str(v) for v in data.values()]
    else:
        paths = []
    return [p if p.startswith(("http://", "https://")) else f"{CDN_URL}/{p.lstrip('/')}" for p in paths]


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@register
class MangaHub(Source):
    key = "mangahub"
    name = "MangaHub"
    base_url = "https://mangahub.io"
    rate_limit = 2.0
    #: The API serves several sister sites; ``m01`` is mangahub.io.
    api_site = "m01"

    def __init__(self, http=None) -> None:
        super().__init__(http)
        self._api_key = secrets.token_hex(16)
        self._crypto: dict[str, Any] | None = None
        self._crypto_fetched = 0.0

    # ------------------------------------------------------------------ API

    @property
    def _host(self) -> str:
        return urllib.parse.urlparse(self.base_url).hostname or ""

    def _post_graphql(self, query: str) -> dict[str, Any]:
        self.http.set_cookie("mhub_access", self._api_key, self._host)
        resp = self.http.post(
            f"{self.base_url}/graphql",
            json={"query": query},
            headers={
                "Accept": "application/json",
                "x-mhub-access": self._api_key,
                "Origin": self.base_url,
                "Referer": f"{self.base_url}/",
            },
        )
        return resp.json()

    def _refresh_key(self, refresh_url: str | None) -> None:
        url = refresh_url or f"{self.base_url}/chapter/martial-peak/chapter-{secrets.randbelow(2000) + 1000}"
        slug = urllib.parse.urlparse(url).path.strip("/").split("/")
        referer = f"{self.base_url}/manga/{slug[1]}" if len(slug) > 1 else self.base_url
        old = self._api_key
        for query in ("?reloadKey=1", ""):
            # The new key arrives as a Set-Cookie; the session's cookie jar keeps it.
            self.http.get(url + query, headers={"Referer": referer}, allow_redirects=False, check=False)
            new = self.http.cookie("mhub_access")
            if new and new != old:
                self._api_key = new
                return

    def graphql(self, query: str, refresh_url: str | None = None) -> dict[str, Any]:
        """Run a query, refreshing the access key once if the API rejects it."""
        for attempt in range(3):
            body = self._post_graphql(query)
            errors = body.get("errors") or []
            if not errors:
                return body.get("data") or {}
            message = "; ".join(str(e.get("message", e)) for e in errors)
            if not _API_ERROR.search(message) or attempt == 2:
                raise SourceError(f"MangaHub API error: {message}")
            if attempt == 0:
                self._refresh_key(refresh_url)
            else:
                self._api_key = secrets.token_hex(16)
        raise SourceError("unreachable")

    def _chapter_crypto(self) -> dict[str, Any]:
        if self._crypto is None or time.time() - self._crypto_fetched > 600:
            resp = self.http.get(
                f"{self.base_url}/api/chapter-crypto",
                headers={"Accept": "application/json", "x-mhub-access": self._api_key},
            )
            self._crypto = resp.json()
            self._crypto_fetched = time.time()
        return self._crypto

    # -------------------------------------------------------------- Source

    def _thumb(self, image: str | None) -> str | None:
        if not image or not image.strip():
            return None
        return image if image.startswith("http") else f"{THUMB_URL}/{image.lstrip('/')}"

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        q = f"""{{
            search(x: {self.api_site}, q: {_gql_str(query)}, genre: "all", mod: POPULAR,
                   hideNSFW: false, hideYaoi: false, offset: {(page - 1) * 30}) {{
                rows {{ title, slug, image }}
            }}
        }}"""
        rows = (self.graphql(q).get("search") or {}).get("rows") or []
        return [
            SeriesSummary(
                source=self.key,
                series_id=r["slug"],
                title=r["title"],
                cover_url=self._thumb(r.get("image")),
                url=f"{self.base_url}/manga/{r['slug']}",
            )
            for r in rows
        ]

    def get_series(self, series_id: str) -> SeriesDetails:
        q = f"""{{
            manga(x: {self.api_site}, slug: {_gql_str(series_id)}) {{
                title, slug, status, image, author, artist, genres, description,
                alternativeTitle,
                chapters {{ number, title, date }}
            }}
        }}"""
        data = self.graphql(q, refresh_url=f"{self.base_url}/manga/{series_id}").get("manga")
        if not data:
            raise SourceError(f"Series not found on MangaHub: {series_id}")
        return self.parse_series(series_id, data)

    def parse_series(self, series_id: str, data: dict[str, Any]) -> SeriesDetails:
        def split(value: str | None, sep: str = ",") -> list[str]:
            return [s.strip() for s in (value or "").split(sep) if s.strip()]

        chapters = [
            ChapterInfo(
                source=self.key,
                series_id=series_id,
                chapter_id=f"{c['number']:g}" if isinstance(c["number"], float) else str(c["number"]),
                number=float(c["number"]),
                title=re.sub(r"\s+", " ", c.get("title") or "").strip() or None,
                published_at=_parse_date(c.get("date")),
                url=f"{self.base_url}/chapter/{series_id}/chapter-{float(c['number']):g}",
            )
            for c in data.get("chapters") or []
        ]
        chapters.sort(key=lambda c: c.number)
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=data.get("title") or series_id,
            url=f"{self.base_url}/manga/{series_id}",
            cover_url=self._thumb(data.get("image")),
            description=(data.get("description") or "").strip() or None,
            authors=split(data.get("author"), ";"),
            artists=split(data.get("artist"), ";"),
            genres=split(data.get("genres")),
            alt_titles=split(data.get("alternativeTitle"), ";"),
            status=SeriesStatus.parse(data.get("status")),
            chapters=chapters,
        )

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        q = f"""{{
            chapter(x: {self.api_site}, slug: {_gql_str(chapter.series_id)}, number: {chapter.number:g}) {{
                pages, mangaID, number
            }}
        }}"""
        data = self.graphql(q, refresh_url=chapter.url).get("chapter")
        if not data or not data.get("pages"):
            raise SourceError(f"No pages for {chapter.series_id} chapter {chapter.number_str}")
        pages = data["pages"]
        if pages.startswith("enc:v1"):
            pages = decrypt_pages(pages, self._chapter_crypto())
        headers = {"Referer": f"{self.base_url}/"}
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(parse_page_list(pages))]

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True
    #: The updates page shows no dates (30 series a page, newest first, about 30 an hour),
    #: so each check reads this many pages and the caller skips chapters it saw before.
    latest_pages = 4

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        out: dict[str, LatestUpdate] = {}
        for page in range(1, min(max_pages, self.latest_pages) + 1):
            url = f"{self.base_url}/updates" + (f"/page/{page}" if page > 1 else "")
            html = self.http.get(url, headers={"Referer": f"{self.base_url}/"}).text
            found = self.parse_latest(html)
            for up in found:
                out.setdefault(up.series_id, up)
            if not found:
                break
        return list(out.values())

    def parse_latest(self, html: str) -> list[LatestUpdate]:
        out: list[LatestUpdate] = []
        for m in _UPDATE_ITEM.finditer(html):
            block = m.group(0)
            series = _UPDATE_SERIES.search(block)
            chapter = _UPDATE_CHAPTER.search(block)
            if not series:
                continue
            slug, title = series.group(1), _html_text(series.group(2))
            if not title:
                continue
            numbers = [float(chapter.group(2))] if chapter and chapter.group(1) == slug else []
            img = _UPDATE_IMG.search(block)
            out.append(LatestUpdate(source=self.key, series_id=slug, title=title, numbers=numbers,
                                    url=f"{self.base_url}/manga/{slug}", cover_url=img.group(1) if img else None))
        return out

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        if parsed.hostname not in (self._host, f"www.{self._host}"):
            return None
        parts = parsed.path.strip("/").split("/")
        if len(parts) >= 2 and parts[0] in ("manga", "chapter"):
            return parts[1]
        return None
