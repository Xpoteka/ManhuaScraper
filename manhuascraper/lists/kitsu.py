"""Kitsu: a user's manga library, read through the public JSON:API.

https://kitsu.docs.apiary.io/ - no key needed for public libraries.

* ``GET /api/edge/users?filter[slug]=...`` (or ``filter[name]``)  user -> id
* ``GET /api/edge/library-entries?filter[userId]=..&filter[kind]=manga&include=manga``
"""

from __future__ import annotations

import re
from typing import Any

from .base import COMPLETED, DROPPED, PAUSED, PLANNING, READING, ListEntry, ListError, ListField, ListProvider, dedupe

SITE = "https://kitsu.app"
API = f"{SITE}/api/edge"
_STATUS = {"current": READING, "planned": PLANNING, "completed": COMPLETED, "on_hold": PAUSED, "dropped": DROPPED}
_KINDS = {"manga": "Manga", "manhwa": "Manhwa", "manhua": "Manhua", "oneshot": "One-shot", "novel": "Novel",
          "doujin": "Doujinshi", "oel": "OEL"}
PAGE = 500
_HEADERS = {"Accept": "application/vnd.api+json"}


class Kitsu(ListProvider):
    key = "kitsu"
    name = "Kitsu"
    base_url = SITE
    description = "The manga library of a Kitsu user."
    fields = [ListField("username", "Kitsu user name", "Your profile name, or paste the link to the profile.",
                        "e.g. vikhyat")]
    rate_limit = 2.0

    def user_id(self, value: str) -> str:
        value = value.strip().strip("/")
        m = re.search(r"kitsu\.(?:app|io)/users/([^/?#]+)", value)
        if m:
            value = m.group(1)
        if value.isdigit():
            return value
        for flt in ("slug", "name"):
            data = self._json("GET", f"{API}/users", f"the user {value}", params={f"filter[{flt}]": value},
                              headers=_HEADERS)
            users = data.get("data") or []
            exact = [u for u in users if str((u.get("attributes") or {}).get(flt) or "").casefold() == value.casefold()]
            if exact:
                return str(exact[0]["id"])
        raise ListError(f"Kitsu has no user called {value}")

    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        value = str(settings.get("username") or "")
        if not value.strip():
            raise ListError("No Kitsu user name")
        uid = self.user_id(value)
        params: dict[str, str] | None = {
            "filter[userId]": uid, "filter[kind]": "manga", "include": "manga",
            "fields[libraryEntries]": "status,manga",
            "fields[manga]": "canonicalTitle,titles,abbreviatedTitles,subtype,slug,posterImage",
            "page[limit]": str(PAGE), "page[offset]": "0",
        }
        url: str | None = f"{API}/library-entries"
        out: dict[str, ListEntry] = {}
        while url:
            data = self._json("GET", url, f"the library of {value}", params=params, headers=_HEADERS)
            for e in self.parse(data):
                out.setdefault(e.external_id, e)
            url, params = (data.get("links") or {}).get("next"), None
        return list(out.values())

    @staticmethod
    def parse(data: dict[str, Any]) -> list[ListEntry]:
        manga = {m["id"]: m.get("attributes") or {} for m in data.get("included") or [] if m.get("type") == "manga"}
        out = []
        for e in data.get("data") or []:
            rel = ((e.get("relationships") or {}).get("manga") or {}).get("data") or {}
            mid = rel.get("id")
            if not mid or mid not in manga:
                continue
            a = manga[mid]
            titles = a.get("titles") or {}
            title = titles.get("en") or a.get("canonicalTitle") or titles.get("en_jp") or mid
            poster = a.get("posterImage") or {}
            out.append(ListEntry(
                external_id=str(mid),
                title=title,
                alt_titles=dedupe([a.get("canonicalTitle"), *titles.values(), *(a.get("abbreviatedTitles") or [])],
                                  skip=title),
                status=_STATUS.get((e.get("attributes") or {}).get("status") or "", READING),
                kind=_KINDS.get(a.get("subtype") or "", a.get("subtype")),
                url=f"{SITE}/manga/{a.get('slug') or mid}",
                cover_url=poster.get("large") or poster.get("medium") or poster.get("original"),
                ids={"kitsu": str(mid)},
            ))
        return out
