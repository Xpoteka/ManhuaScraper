"""MangaDex: a public MDList (a custom list of series anyone with the link can see).

Public JSON API, no key needed: https://api.mangadex.org/docs/

* ``GET /list/<uuid>``                     the list and the ids of its series
* ``GET /manga?ids[]=...&includes[]=cover_art``  their titles, 100 at a time

Following lists ("Library") need a MangaDex login with a password, which
ManhuaScraper never asks for; put the series in a public MDList instead.

Entries carry the MangaDex id, and the MangaUpdates id when MangaDex links
to it, so most of them need no title matching.
"""

from __future__ import annotations

import re
from typing import Any

from .. import __version__
from ..indexers.mangadex import _RATINGS, _UUID, MangaDex
from .base import ListEntry, ListError, ListField, ListProvider

API = "https://api.mangadex.org"
BATCH = 100


def list_id_from(value: str) -> str | None:
    m = _UUID.search(value or "")
    return m.group(0).lower() if m else None


def mangaupdates_id(link: str | None) -> str | None:
    """MangaDex stores the MangaUpdates link as its new-style base-36 id (``6z1uqw7``).

    Old numeric ids from before 2022 are a different numbering; they are skipped.
    """
    if not link or not re.fullmatch(r"[0-9a-z]{6,8}", link) or link.isdigit():
        return None
    return str(int(link, 36))


class MangaDexList(ListProvider):
    key = "mangadex"
    name = "MangaDex MDList"
    base_url = "https://mangadex.org"
    description = ("A public MangaDex list (MDList). Your followed series need a password to read, "
                   "so copy them to a public list and paste its link here.")
    fields = [ListField("list", "List link", "The link to the MDList, or its id. Its visibility must be public.",
                        "https://mangadex.org/list/…")]
    rate_limit = 2.0
    has_statuses = False

    def __init__(self, http=None) -> None:
        super().__init__(http)
        session = getattr(self.http, "session", None)
        if session is not None:  # MangaDex challenges browser-like clients
            session.headers["User-Agent"] = f"ManhuaScraper/{__version__}"
        self._parser = MangaDex.__new__(MangaDex)  # only its parsing helpers are used

    def check_settings(self, settings: dict[str, Any]) -> dict[str, str]:
        out = super().check_settings(settings)
        lid = list_id_from(out["list"])
        if not lid:
            raise ValueError("That is not a MangaDex list link")
        out["list"] = lid
        return out

    def describe(self, settings: dict[str, Any]) -> str:
        return "MangaDex list"

    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        lid = list_id_from(str(settings.get("list") or ""))
        if not lid:
            raise ListError("No MangaDex list link")
        data = self._json("GET", f"{API}/list/{lid}", "this list", headers={"Accept": "application/json"})
        if data.get("result") != "ok":
            raise ListError("MangaDex did not return the list (is it public?)")
        ids = [r["id"] for r in data["data"].get("relationships") or [] if r.get("type") == "manga"]
        out = []
        for i in range(0, len(ids), BATCH):
            params = [("limit", str(BATCH)), ("includes[]", "cover_art"),
                      *[("ids[]", x) for x in ids[i:i + BATCH]], *[("contentRating[]", r) for r in _RATINGS],
                      ("contentRating[]", "pornographic")]
            page = self._json("GET", f"{API}/manga", "the series of this list", params=params,
                              headers={"Accept": "application/json"})
            out.extend(self.parse(m) for m in page.get("data") or [])
        return out

    def parse(self, m: dict[str, Any]) -> ListEntry:
        s = self._parser.parse_summary(m)
        ids = {"mangadex": s.indexer_id}
        links = (m.get("attributes") or {}).get("links") or {}
        mu = mangaupdates_id(links.get("mu"))
        if mu:
            ids["mangaupdates"] = mu
        for key, link in (("anilist", "al"), ("myanimelist", "mal"), ("kitsu", "kt")):
            if links.get(link):
                ids[key] = str(links[link])
        return ListEntry(external_id=s.indexer_id, title=s.title, alt_titles=s.alt_titles, status=None,
                         kind=s.type, url=s.url, cover_url=s.cover_url, ids=ids)
