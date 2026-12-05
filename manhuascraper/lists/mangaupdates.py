"""MangaUpdates: a member's public lists (Reading, Wish, Complete, Unfinished, On Hold and custom lists).

Public JSON API, no key needed: https://api.mangaupdates.com/

* ``POST /v1/members/search``                   user name -> user id
* ``GET  /v1/lists/public/<user_id>``           the member's public lists
* ``POST /v1/lists/public/<user_id>/search/<list_id>``  the series on one list

Entries carry the MangaUpdates series id, so they need no title matching
when MangaUpdates is the indexer (the default).
"""

from __future__ import annotations

import re
from typing import Any

from .base import COMPLETED, DROPPED, PAUSED, PLANNING, READING, ListEntry, ListError, ListField, ListProvider

API = "https://api.mangaupdates.com/v1"
_STATUS = {"read": READING, "wish": PLANNING, "complete": COMPLETED, "unfinished": DROPPED, "hold": PAUSED}
PER_PAGE = 100


class MangaUpdatesList(ListProvider):
    key = "mangaupdates"
    name = "MangaUpdates"
    base_url = "https://www.mangaupdates.com"
    description = ("The public lists of a MangaUpdates member: Reading, Wish, Complete, Unfinished, On Hold "
                   "and custom lists. Make the lists public in your MangaUpdates list options.")
    fields = [ListField("username", "MangaUpdates user name", "Or paste the link to the profile.", "e.g. lambchopsil")]
    rate_limit = 1.0

    def _post(self, path: str, body: dict, what: str) -> Any:
        return self._json("POST", f"{API}{path}", what, json=body, headers={"Accept": "application/json"})

    def user_id(self, value: str) -> int:
        value = value.strip()
        m = re.search(r"mangaupdates\.com/member/([0-9a-z]+)", value)
        if m:
            return int(m.group(1), 36)  # new-style links carry the id in base 36
        m = re.search(r"mangaupdates\.com/(?:members|lists)\.html\?id=(\d+)", value)
        if m:
            return int(m.group(1))
        data = self._post("/members/search", {"search": value, "perpage": 25}, f"the member {value}")
        for r in data.get("results") or []:
            rec = r.get("record") or {}
            if str(rec.get("username", "")).casefold() == value.casefold():
                return int(rec["user_id"])
        raise ListError(f"MangaUpdates has no member called {value}")

    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        value = str(settings.get("username") or "")
        if not value.strip():
            raise ListError("No MangaUpdates user name")
        uid = self.user_id(value)
        lists = self._json("GET", f"{API}/lists/public/{uid}", f"the lists of {value}",
                           headers={"Accept": "application/json"})
        if not lists:
            raise ListError(f"{value} has no public lists on MangaUpdates; make them public in the list options")
        out: dict[str, ListEntry] = {}
        for lst in lists:
            status = _STATUS.get(lst.get("type") or "", READING)
            page = 1
            while True:
                data = self._post(f"/lists/public/{uid}/search/{lst['list_id']}", {"page": page, "perpage": PER_PAGE},
                                  f"the list {lst.get('title')}")
                rows = data.get("results") or []
                for r in rows:
                    sid = str(r.get("series_id") or "")
                    if sid and sid not in out:  # a series on several lists keeps the first (Reading comes first)
                        out[sid] = self.parse(r, status)
                if not rows or page * int(data.get("per_page") or PER_PAGE) >= int(data.get("total_hits") or 0):
                    break
                page += 1
        return list(out.values())

    @staticmethod
    def parse(r: dict[str, Any], status: str) -> ListEntry:
        sid = str(r["series_id"])
        return ListEntry(external_id=sid, title=str(r.get("series_title") or sid), status=status,
                         url=r.get("series_url"), ids={"mangaupdates": sid})
