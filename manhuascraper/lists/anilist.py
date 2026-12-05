"""AniList: a user's manga list, read through the public GraphQL API.

https://docs.anilist.co/ - no key needed for lists that are public (the
default on AniList). One request returns the whole list.
"""

from __future__ import annotations

import re
from typing import Any

from .base import COMPLETED, DROPPED, PAUSED, PLANNING, READING, ListEntry, ListError, ListField, ListProvider, dedupe

API = "https://graphql.anilist.co"

QUERY = """
query ($user: String) {
  MediaListCollection(userName: $user, type: MANGA) {
    lists {
      entries {
        status
        media {
          id idMal format countryOfOrigin siteUrl synonyms
          title { romaji english native }
          coverImage { large }
        }
      }
    }
  }
}
"""

_STATUS = {"CURRENT": READING, "REPEATING": READING, "PLANNING": PLANNING, "COMPLETED": COMPLETED,
           "PAUSED": PAUSED, "DROPPED": DROPPED}
_COUNTRY = {"JP": "Manga", "KR": "Manhwa", "CN": "Manhua", "TW": "Manhua", "HK": "Manhua"}


def user_from(value: str) -> str:
    """A user name, or the name in a profile link such as https://anilist.co/user/Kenny/mangalist."""
    m = re.search(r"anilist\.co/user/([^/?#]+)", value)
    return m.group(1) if m else value.strip().strip("/")


class AniList(ListProvider):
    key = "anilist"
    name = "AniList"
    base_url = "https://anilist.co"
    description = "The manga list of an AniList user. The list must be public (the default)."
    fields = [ListField("username", "AniList user name", "Or paste the link to the profile.", "e.g. Kenny")]
    rate_limit = 0.5  # AniList allows 30 requests a minute

    def check_settings(self, settings: dict[str, Any]) -> dict[str, str]:
        out = super().check_settings(settings)
        out["username"] = user_from(out["username"])
        return out

    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        user = user_from(str(settings.get("username") or ""))
        if not user:
            raise ListError("No AniList user name")
        data = self._json("POST", API, f"the user {user}", check=False,
                          json={"query": QUERY, "variables": {"user": user}},
                          headers={"Accept": "application/json", "Content-Type": "application/json"})
        errors = data.get("errors") or []
        if errors:
            msg = errors[0].get("message") or "error"
            if "not found" in msg.lower():
                raise ListError(f"AniList has no user called {user}")
            if "private" in msg.lower():
                raise ListError(f"The AniList list of {user} is private; make it public in the AniList settings")
            raise ListError(f"AniList: {msg}")
        coll = (data.get("data") or {}).get("MediaListCollection") or {}
        return self.parse(coll)

    @staticmethod
    def parse(coll: dict[str, Any]) -> list[ListEntry]:
        out: dict[str, ListEntry] = {}
        for lst in coll.get("lists") or []:
            for e in lst.get("entries") or []:
                m = e.get("media") or {}
                if not m.get("id") or str(m["id"]) in out:
                    continue  # also in a custom list
                t = m.get("title") or {}
                title = t.get("english") or t.get("romaji") or t.get("native") or str(m["id"])
                fmt = (m.get("format") or "").upper()
                kind = ("Novel" if fmt == "NOVEL" else "One-shot" if fmt == "ONE_SHOT"
                        else _COUNTRY.get(m.get("countryOfOrigin") or "", "Manga"))
                ids = {"anilist": str(m["id"])}
                if m.get("idMal"):
                    ids["myanimelist"] = str(m["idMal"])
                out[str(m["id"])] = ListEntry(
                    external_id=str(m["id"]),
                    title=title,
                    alt_titles=dedupe([t.get("romaji"), t.get("english"), *(m.get("synonyms") or []), t.get("native")],
                                      skip=title),
                    status=_STATUS.get(e.get("status") or "", READING),
                    kind=kind,
                    url=m.get("siteUrl"),
                    cover_url=(m.get("coverImage") or {}).get("large"),
                    ids=ids,
                )
        return list(out.values())
